"""Transport reuse; fixture scripts never become controller policy."""
import hashlib
import json
from pathlib import Path
import time
from datetime import datetime, timezone

from pydantic import ValidationError
from .adapters import bootstrap
from .store import data, read_json

PROMPTS = Path(__file__).resolve().parent / "resources/prompts"


def final_response(raw, metadata):
    """Responses output_text may concatenate commentary and final-answer JSON."""
    final = [item for item in metadata.get('raw_output', [])
             if item.get('type')=='message' and item.get('phase') in {'final_answer','final'}]
    if not final:
        return raw
    return ''.join(part['text'] for part in final[-1].get('content', []) if part.get('type')=='output_text')


def resolve_citations(value, payload):
    """Resolve uniquely quoted text; preserve raw model output and never guess meaning."""
    documents = {}
    for key, version_key in [('document', 'document_version'), ('before', 'before_document_version'),
                             ('after', 'after_document_version')]:
        if key in payload and version_key in payload:
            documents[payload[version_key]] = payload[key]
    changes = []
    def visit(node, path=''):
        if isinstance(node, dict):
            # An absence claim has no quote; its scope is a referenced source range.
            # Materialize that redundant scope text without changing the claim.
            scope=node.get('scope')
            if node.get('kind')=='absence' and isinstance(scope,dict) and scope.get('quote')=='':
                text=documents.get(scope.get('document_version'))
                start,end=scope.get('start'),scope.get('end')
                if isinstance(text,str) and isinstance(start,int) and isinstance(end,int) and 0<=start<end<=len(text):
                    scope['quote']=text[start:end]
                    changes.append({'path':path+'/scope','reason':'부재 근거의 명시된 원문 범위에서 scope 인용을 채움'})
            if {'document_version','start','end','quote'} <= node.keys():
                text = documents.get(node['document_version'])
                quote, start, end = node['quote'], node['start'], node['end']
                if (isinstance(text,str) and isinstance(quote,str) and quote
                        and isinstance(start,int) and isinstance(end,int)
                        and text[start:end] != quote and text.count(quote) == 1):
                    position = text.index(quote)
                    node['start'], node['end'] = position, position+len(quote)
                    changes.append({'path':path,'before':[start,end],'after':[node['start'],node['end']],
                                    'reason':'원문에서 정확히 한 번 나타나는 인용으로 위치 확인'})
            for key, item in node.items(): visit(item, path+'/'+str(key))
        elif isinstance(node, list):
            for index, item in enumerate(node): visit(item, path+'/'+str(index))
    visit(value)
    return changes


class Provider:
    def __init__(self, config, store):
        bootstrap(config)
        self.config, self.store = config, store
        pending = store.path / 'pending_call.json'
        if pending.exists():
            old = read_json(pending)
            target = f"calls/{old['call_id']}.json"
            if not (store.path / target).exists():
                store.write(target,{**old,'status':'interrupted','error_type':'ProcessInterrupted',
                    'note':'Response unavailable; any reserved cost remains charged conservatively.'})
            pending.unlink()
        self.index = len(list((store.path / "calls").glob("*.json")))
        self.transports = {}
        self.context = {}
        self.script = read_json(config.fixture_path)["calls"] if config.backend == "fixture" and config.fixture_path else []

    def _transport(self, role):
        from writing_feedback._compat.config import ModelConfig, load_config
        from writing_feedback._compat.llm.openai_transport import OpenAITransport
        from writing_feedback._compat.eval.costs import ReservedFailureBudgetTransport
        import yaml
        effort = "low" if role.startswith("controller") else "none"
        if effort not in self.transports:
            legacy = load_config(Path(self.config.legacy_root) / self.config.legacy_config)
            pricing = Path(self.config.legacy_root) / "configs/api_pricing_2026-10-15.yaml"
            self.rates = yaml.safe_load(pricing.read_text())["models"][self.config.model]
            model = ModelConfig(provider="openai", model=self.config.model, reasoning_effort=effort,
                temperature=0 if effort == "none" else None, max_output_tokens=self.config.max_output_tokens, timeout_s=180)
            raw = OpenAITransport(model, Path(legacy.llm.env_file), max_calls=self.config.max_calls)
            self.transports[effort] = ReservedFailureBudgetTransport(raw, self.rates, self.config.budget_usd,
                ledger_path=self.store.path / "budget.json")
        return self.transports[effort]

    def request(self, role, payload, schema, validate=None, transform=None):
        payload=dict(payload)
        lookup=payload.pop('_prescription_lookup',None)
        prompt = (PROMPTS / f"{role}.md").read_text(encoding="utf-8")
        repair = None
        attempts = 3 if self.config.backend == 'live_llm' else 2
        output_limit = self.config.max_output_tokens
        for attempt in range(attempts):
            if self.index >= self.config.max_calls:
                raise RuntimeError("call_budget_exhausted")
            index = self.index
            self.index += 1
            message = {**data(payload)}
            if repair:
                message["format_repair"] = repair
            record = {"role":role, "backend":self.config.backend, "attempt":attempt,
                "call_id":f"{index+1:04}", "context":dict(self.context),
                "started_at":datetime.now(timezone.utc).isoformat(),
                "prompt_sha256":hashlib.sha256(prompt.encode()).hexdigest(), "prompt":prompt,
                "input":message, "schema":schema.model_json_schema(), "usage":None, "cost_usd":None,
                "model":self.config.model if self.config.backend == "live_llm" else "scripted-fixture",
                "status":"started"}
            if lookup:
                record['lookup']=lookup
                self.last_lookup={**lookup,'call_id':record['call_id']}
            started = time.monotonic()
            self.store.event("call_started", call_id=record['call_id'], role=role,
                             context=record['context'], attempt=attempt)
            self.store.write('pending_call.json',record,replace=True)
            transport = None
            try:
                if self.config.backend == "fixture":
                    if index >= len(self.script):
                        raise RuntimeError("fixture 응답이 소진되었습니다; live로 전환하지 않습니다")
                    scripted = self.script[index]
                    if scripted["role"] != role:
                        raise RuntimeError(f"fixture 호출 순서 불일치: {role}")
                    raw = scripted["response"]
                    raw = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
                else:
                    transport = self._transport(role)
                    messages = [{"role":"system", "content":prompt},
                                {"role":"user", "content":json.dumps(message, ensure_ascii=False)}]
                    params = transport.parameters(schema.model_json_schema(), role)
                    params['max_output_tokens'] = output_limit
                    record['max_output_tokens'] = output_limit
                    raw, usage = transport.complete(agent=role, messages=messages, params=params)
                record["raw_output"] = raw
                selected = final_response(raw, transport.last_metadata) if transport else raw
                if selected != raw:
                    record['selected_final_output'] = selected
                value = json.loads(selected)
                record['citation_resolutions'] = resolve_citations(value, payload)
                parsed = schema.model_validate(value)
                if transform:
                    parsed = transform(parsed)
                if record['citation_resolutions'] or transform:
                    record['resolved_output'] = data(parsed)
                if validate:
                    validate(parsed)
                record["status"] = "validated"
                return parsed
            except (ValidationError, ValueError) as exc:
                record.update(status="invalid", error_type=type(exc).__name__)
                # Validation details are about public output contracts, never SDK credentials.
                repair = {"error":str(exc), "previous_output":record.get("raw_output", "")}
                record["validation_error"] = str(exc)
                if attempt == attempts-1:
                    raise ValueError("구조화 응답 복구 후에도 유효하지 않습니다; calls 기록 확인") from None
            except Exception as exc:
                record.update(status="error", error_type=type(exc).__name__)
                metadata = transport.last_metadata if transport else {}
                truncated = (metadata.get('incomplete_details') or {}).get('reason')=='max_output_tokens'
                transient = type(exc).__name__ in {'APITimeoutError','APIConnectionError','RateLimitError','InternalServerError'}
                if attempt < attempts-1 and (truncated or transient):
                    output_limit = min(self.config.max_output_tokens*2, output_limit*2) if truncated else output_limit
                    repair = {'error':'Previous output was truncated; return concise complete JSON using sentence IDs.'} if truncated else repair
                    record['retry_reason'] = 'output_truncated' if truncated else 'transient_provider_error'
                else:
                    raise RuntimeError(f"{role} 호출 실패: {type(exc).__name__}") from None
            finally:
                if transport:
                    from writing_feedback._compat.eval.costs import token_cost
                    record["usage"] = transport.last_usage or None
                    record["cost_usd"] = token_cost(transport.last_usage, self.rates) if transport.last_usage else None
                    record["provider"] = transport.last_metadata
                record["latency_s"] = time.monotonic() - started
                record["finished_at"] = datetime.now(timezone.utc).isoformat()
                self.store.write(f"calls/{index+1:04}.json", record)
                (self.store.path/'pending_call.json').unlink(missing_ok=True)
                self.store.event("call_finished", call_id=record['call_id'], role=role,
                    context=record['context'], status=record['status'], latency_s=record['latency_s'])

    def close(self):
        for transport in self.transports.values():
            transport.close()
