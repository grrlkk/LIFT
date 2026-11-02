"""Read-only wrappers around verified FEAK/para_agent contracts."""
import hashlib
import importlib
import json
from pathlib import Path
import sys
from typing import Protocol

from .schemas import Diagnosis, RubricScore, ToolResult


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def bootstrap(config):
    """Compatibility hook for saved runs; core helpers are bundled with LIFT."""
    from ._compat import text as _text, observations as _observations


def native_settings(config):
    """Native scoring is optional and requires an explicit local model config."""
    from ._compat.config import load_config
    if not config.native_config:
        raise ValueError("Set native_config to a local YAML file for native Kanana scoring")
    return load_config(config.native_config)


class ScorerAdapter(Protocol):
    def score(self, question: str, text: str) -> ToolResult: ...


class Tools:
    """Independent status per tool; no score/feature imputation on failure."""
    def __init__(self, config, directory):
        bootstrap(config)
        self.config, self.directory = config, Path(directory)
        self.service = None
        self.scoring_calls = self.feature_calls = 0

    def _native(self):
        if self.service is None:
            from writing_feedback._compat.config import load_config
            from writing_feedback._compat.diagnose.scorer_adapter import KananaScorerAdapter
            from writing_feedback._compat.diagnose.contracts import read_legacy_contract
            from types import SimpleNamespace
            cfg = native_settings(self.config)
            cfg.scorer.cache_dir = str(self.directory.resolve() / "cache/scorer")
            # Use the existing deterministic FEAK scorer path (k=1). The old
            # staged experiment's N=32 wrapper is a separate measurement mode.
            cfg.internal_kanana_n = 0
            self.contract = read_legacy_contract(cfg.features.package_path)
            scorer = KananaScorerAdapter(cfg.scorer, self.contract['rubric_keys'],
                                        log_path=self.directory / "native_tools.jsonl")
            self.service = SimpleNamespace(scorer=scorer, close=scorer.close)
        return self.service

    def _result(self, text, component):
        backend = self.config.tools
        return dict(status="unavailable", backend=backend, document_hash=digest(text),
                    reason=f"{component} 연결이 설정되지 않았습니다")

    def score(self, question, text, *, use_cache=True):
        self.scoring_calls += 1
        base = self._result(text, "scorer")
        if self.config.tools == "fixture":
            return ToolResult(**{**base, "status": "available", "reason": None,
                "model_or_tool_version": "synthetic-tool-fixture-v1", "raw": {"synthetic": True},
                "rubric_scores": [RubricScore(rubric_id="fixture_clarity", label="테스트용 명료성",
                    score=2, min_score=1, max_score=3)]})
        if self.config.tools == "precomputed":
            saved = json.loads(Path(self.config.precomputed_path).read_text(encoding="utf-8"))
            row = saved.get(digest(question + "\0" + text))
            if row is None:
                return ToolResult(**{**base, "reason": "문항·문서 해시가 일치하는 사전 계산값 없음"})
            value = ToolResult.model_validate(row["scorer"])
            if value.document_hash != digest(text):
                raise ValueError("사전 계산 문서 해시 불일치")
            return value.model_copy(update={"backend": "precomputed:" + value.backend})
        if self.config.tools != "native":
            return ToolResult(**base)
        try:
            service = self._native()
            native=service.scorer._ensure_backend()
            # The legacy scorer uses genre only as an output annotation, never
            # in prepare_input or numerical scoring. Unknown is explicitly None.
            # Register the current question in memory, without guessing a label
            # or writing a fabricated metadata file.
            native.genres[digest(question)]={"genre":None}
            values, rationales = service.scorer.score(text, question, use_cache=use_cache)
            labels = self.contract["rubric_names_ko"]
            keys = self.contract["rubric_keys"]
            if isinstance(labels, list):
                labels = dict(zip(keys, labels))
            # 1–9 is verified in FEAK verak/v3/score/kanana.py (digit logits).
            return ToolResult(status="available", backend="verak.v3.score.kanana.KananaScorer",
                model_or_tool_version=service.scorer.backend.fingerprint, document_hash=digest(text),
                raw={"scores": values, "rationales": rationales, "contract": self.contract["sources"],
                     "method": "expected_digit_k1", "genre": None,
                     "genre_required":False,"runtime":self.runtime_status()},
                rubric_scores=[RubricScore(rubric_id=k, label=labels[k], score=v, min_score=1, max_score=9)
                               for k, v in values.items()])
        except Exception as exc:
            return ToolResult(**{**base, "status": "error", "reason": f"Kanana 실패: {type(exc).__name__}; native_tools.jsonl 확인"})

    def runtime_status(self, *, verify_weights=False):
        """Observe the actually loaded PEFT model, not merely its config file."""
        native=self._native().scorer._ensure_backend()
        model=native.model
        from peft import PeftModel
        import torch
        active=list(model.active_adapters)
        layers=[m for m in model.modules() if hasattr(m,"lora_A") and hasattr(m,"lora_B")]
        params=[(n,p) for n,p in model.named_parameters() if "lora_" in n]
        configs={name:{"peft_type":str(model.peft_config[name].peft_type),
                       "r":model.peft_config[name].r,"lora_alpha":model.peft_config[name].lora_alpha,
                       "inference_mode":model.peft_config[name].inference_mode} for name in active}
        device=model.device
        result={"cuda_available":torch.cuda.is_available(),"model_device":str(device),
            "gpu_name":torch.cuda.get_device_name(device) if device.type=="cuda" else None,
            "peft_model":isinstance(model,PeftModel),"active_adapters":active,"adapter_configs":configs,
            "lora_layers":len(layers),"enabled_lora_layers":sum(not m.disable_adapters for m in layers),
            "lora_parameter_tensors":len(params),"lora_devices":sorted({str(p.device) for _,p in params}),
            "base_model_path":str(native.config['paths']['policy_base']),
            "adapter_path":str(native.config['paths']['scorer_adapter']),
            "load_in_4bit":bool(getattr(model,'is_loaded_in_4bit',False)),
            "trainable_parameters":sum(p.numel() for p in model.parameters() if p.requires_grad)}
        if verify_weights:
            from writing_feedback._compat.artifacts import file_hash
            result["adapter_weights_sha256"]=file_hash(Path(result['adapter_path'])/'adapter_model.safetensors')
            result["nonzero_lora_b_tensors"]=sum(bool(torch.count_nonzero(p).item()) for n,p in params if 'lora_B' in n)
        return result

    def diagnose(self, question, text):
        return Diagnosis(scorer=self.score(question, text))

    def close(self):
        if self.service is not None:
            self.service.close()


def units(text, version):
    from writing_feedback._compat.text import sentence_spans
    return [{"document_version": version, **s} for s in sentence_spans(text)]


def compare(before, after, tasks):
    from writing_feedback._compat.text import sentence_spans
    from writing_feedback._compat.anonymization import MARKER, PLACEHOLDER
    from writing_feedback._compat.observations import Observer
    targets = [{"issue_ids": t.issue_ids, "start": s.start, "end": s.end}
               for t in tasks for s in t.allowed_spans]
    result = Observer(sentence_spans=sentence_spans, marker_pattern=MARKER,
        placeholder_pattern=PLACEHOLDER).compare(before, after, target_ranges=targets)
    # Exact character edits additionally preserve CRLF and whitespace-only changes.
    from difflib import SequenceMatcher
    result["character_changes"] = [dict(kind=k, before=before[a:b], after=after[c:d],
        before_span=[a,b], after_span=[c,d]) for k,a,b,c,d in
        SequenceMatcher(None,before,after,autojunk=False).get_opcodes() if k != "equal"]
    return result
