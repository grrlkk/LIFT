"""Recorded standard-price estimates and a pre-dispatch spending guard."""
import json
import fcntl
import os
from pathlib import Path


def token_cost(usage, rates):
    input_n=usage.get('input_tokens',0)
    output_n=usage.get('output_tokens',0)
    details=usage.get('input_tokens_details') or {}
    cached=details.get('cached_tokens',0) or 0
    writes=details.get('cache_write_tokens',0) or 0
    fresh=max(0,input_n-cached-writes)
    long=input_n>rates['long_context_threshold']
    im=rates['long_input_multiplier'] if long else 1
    om=rates['long_output_multiplier'] if long else 1
    return (im*(fresh*rates['input']+cached*rates['cached_input']+writes*rates['cache_write'])
            +om*output_n*rates['output'])/1e6


def request_upper_estimate(messages,params,rates):
    # UTF-8 bytes upper-bound ordinary byte-BPE text tokens, with additional
    # protocol/schema allowance. Reserve the full output limit before dispatch.
    input_n=len(json.dumps([messages,params],ensure_ascii=False).encode())+4096
    output_n=params.get('max_output_tokens',params.get('max_tokens',2048))
    conservative={**rates,'input':max(rates['input'],rates['cache_write'])}
    return token_cost({'input_tokens':input_n,'output_tokens':output_n},conservative)


class BudgetTransport:
    def __init__(self,transport,rates,budget_usd):
        if budget_usd<=0:raise ValueError('Positive approved budget required')
        self.transport,self.rates,self.budget_usd=transport,rates,budget_usd
        self.spent_usd=0.0

    def __getattr__(self,name):return getattr(self.transport,name)

    def complete(self,*,agent,messages,params):
        self.transport.last_usage={}
        self.transport.last_metadata={}
        reserve=request_upper_estimate(messages,params,self.rates)
        if self.spent_usd+reserve>self.budget_usd:
            raise RuntimeError('Approved budget would be exceeded by the next request reservation')
        try:
            return self.transport.complete(agent=agent,messages=messages,params=params)
        finally:
            self.spent_usd+=token_cost(getattr(self.transport,'last_usage',{}) or {},self.rates)


class ReservedFailureBudgetTransport(BudgetTransport):
    """Retain a conservative reservation when a dispatched call has no usage."""
    def __init__(self,*args,ledger_path=None,**kwargs):
        super().__init__(*args,**kwargs)
        self.unknown_charge_upper_usd=0.0
        self.ledger_path=Path(ledger_path) if ledger_path is not None else None
        if self.ledger_path and self.ledger_path.exists():
            self._load_ledger()

    def complete(self,*,agent,messages,params):
        if self.ledger_path is None:
            return self._complete_reserved(agent=agent,messages=messages,params=params)
        self.ledger_path.parent.mkdir(parents=True,exist_ok=True)
        with self.ledger_path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            if self.ledger_path.exists():
                self._load_ledger()
            reservation=request_upper_estimate(messages,params,self.rates)
            if self.spent_usd+reservation>self.budget_usd:
                raise RuntimeError('Session budget would be exceeded by the next request reservation')
            # Persist before dispatch. A killed process leaves this reservation
            # charged rather than silently resetting the budget on restart.
            self._save_ledger(self.spent_usd+reservation,self.unknown_charge_upper_usd+reservation)
            try:
                return self._complete_reserved(agent=agent,messages=messages,params=params)
            finally:
                self._save_ledger(self.spent_usd,self.unknown_charge_upper_usd)

    def _load_ledger(self):
        saved=json.loads(self.ledger_path.read_text())
        if saved['budget_usd']!=self.budget_usd:
            raise ValueError('Budget differs from the existing session ledger')
        self.spent_usd=saved['spent_upper_usd']
        self.unknown_charge_upper_usd=saved['unknown_charge_upper_usd']

    def _save_ledger(self,spent,unknown):
        temporary=self.ledger_path.with_suffix('.tmp')
        with temporary.open('w') as f:
            json.dump({'budget_usd':self.budget_usd,'spent_upper_usd':spent,
                       'unknown_charge_upper_usd':unknown},f,indent=2)
            f.flush()
            os.fsync(f.fileno())
        temporary.replace(self.ledger_path)

    def _complete_reserved(self,*,agent,messages,params):
        before=self.transport.call_count
        reservation=request_upper_estimate(messages,params,self.rates)
        try:
            return super().complete(agent=agent,messages=messages,params=params)
        except BaseException:
            if self.transport.call_count>before and not self.transport.last_usage:
                self.unknown_charge_upper_usd+=reservation
                self.spent_usd+=reservation
            raise
