"""Frozen, paired live evaluation; scores never enter revision selection.

python -m writing_feedback.evaluation --help
All artifacts stay under one study directory. Provider failures are retained;
rerunning a phase resumes missing work, never selects a better generation.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from datetime import datetime, timezone
import csv
import fcntl
import hashlib
import json
from pathlib import Path
import random
import statistics
import time
from uuid import uuid4

from pydantic import Field, create_model
from .adapters import native_settings, Tools, bootstrap, digest
from .engine import Engine
from .providers import Provider, PROMPTS
from .schemas import Config, Input, Model
from .simulator import FullTextSimulation
from .store import Store, data, read_json


def now():
    return datetime.now(timezone.utc).isoformat()


class SharedBudget:
    """Reserve under a short process-safe lock; release the lock during HTTP.

    Interrupted requests retain reservations. Unknown charges are not silently
    forgiven on restart. This guard enforces money, never educational decisions.
    """
    def __init__(self, path, limit):
        self.path, self.limit = Path(path), limit

    @contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            ledger = read_json(self.path) if self.path.exists() else {
                'budget_usd': self.limit, 'actual_usd': 0., 'unknown_upper_usd': 0.,
                'pending': {}, 'settled_calls': 0}
            if ledger['budget_usd'] != self.limit:
                raise ValueError('Budget differs from frozen ledger')
            yield ledger
            Store(self.path.parent).write(self.path.name, ledger, replace=True)

    def reserve(self, amount, role):
        with self.locked() as ledger:
            used = ledger['actual_usd'] + ledger['unknown_upper_usd'] + sum(
                r['usd'] for r in ledger['pending'].values())
            if used + amount > self.limit:
                raise RuntimeError('Study budget exhausted before dispatch')
            key = uuid4().hex
            ledger['pending'][key] = {'usd': amount, 'role': role, 'time': now()}
            return key

    def settle(self, key, actual, dispatched):
        with self.locked() as ledger:
            reservation = ledger['pending'].pop(key)['usd']
            if actual is not None:
                ledger['actual_usd'] += actual
            elif dispatched:
                ledger['unknown_upper_usd'] += reservation
            ledger['settled_calls'] += int(dispatched)


class SharedBudgetTransport:
    def __init__(self, transport, rates, budget):
        self.transport, self.rates, self.budget = transport, rates, budget

    def __getattr__(self, name):
        return getattr(self.transport, name)

    def complete(self, *, agent, messages, params):
        from writing_feedback._compat.eval.costs import request_upper_estimate, token_cost
        raw = self.transport
        while hasattr(raw, 'transport'):
            raw = raw.transport
        raw.last_usage, raw.last_metadata = {}, {}
        before = raw.call_count
        key = self.budget.reserve(request_upper_estimate(messages, params, self.rates), agent)
        try:
            return self.transport.complete(agent=agent, messages=messages, params=params)
        finally:
            self.budget.settle(key, token_cost(raw.last_usage, self.rates) if raw.last_usage else None,
                               raw.call_count > before)


class StudyProvider(Provider):
    def __init__(self, config, store, budget):
        super().__init__(config, store)
        self.study_budget = budget

    def _transport(self, role):
        transport = super()._transport(role)
        if not isinstance(transport, SharedBudgetTransport):
            effort = 'low' if role.startswith('controller') else 'none'
            transport = SharedBudgetTransport(transport, self.rates, self.study_budget)
            self.transports[effort] = transport
        return transport


def rubric_contract(config):
    bootstrap(config)
    from writing_feedback._compat.config import load_config
    from writing_feedback._compat.diagnose.contracts import read_legacy_contract
    legacy = native_settings(config)
    return read_legacy_contract(legacy.features.package_path)


def source_hashes():
    base = Path(__file__).resolve().parent
    return {str(p.relative_to(base.parent)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted([*base.glob('*.py'), *PROMPTS.glob('*.md')])}


def sample_random(root, dataset, seed=20261017):
    """Freeze the draw before any scoring. Never replace a failed/low-scoring row."""
    path = root / 'random_cohort.json'
    if path.exists():
        return read_json(path)
    bootstrap(Config())
    from writing_feedback._compat.data.loader import iter_source, source_question_essay
    eligible = []
    for line, record in iter_source(dataset):
        question, essay = source_question_essay(record)
        if len(essay.strip()) >= 600:
            eligible.append({'row': line, 'question': question, 'essay': essay,
                'document_sha256': digest(essay), 'source': f'{dataset.resolve()}#line={line}'})
    cases = random.Random(seed).sample(eligible, 30)
    for n, case in enumerate(cases):
        case['gpu'] = n % 2
    manifest = {'created_at': now(), 'sampling': 'random_without_replacement', 'seed': seed,
        'dataset': str(dataset.resolve()), 'dataset_sha256': hashlib.sha256(dataset.read_bytes()).hexdigest(),
        'eligible_n': len(eligible), 'min_characters': 600, 'cases': cases,
        'cohort_sha256': digest(json.dumps(cases, ensure_ascii=False, sort_keys=True))}
    Store(root).write(path.name, manifest)
    print(json.dumps({k: v for k, v in manifest.items() if k != 'cases'}, ensure_ascii=False), flush=True)
    print('frozen_rows=' + str([c['row'] for c in cases]), flush=True)
    return manifest


def score_originals(root, gpu):
    manifest = read_json(root / 'random_cohort.json')
    directory = root / f'originals/gpu{gpu}'
    tools = Tools(Config(tools='native'), directory)
    service = tools._native()
    service.scorer.settings['scorer']['gpu'] = gpu
    service.scorer._ensure_backend()
    Store(directory).write('runtime.json', tools.runtime_status(verify_weights=True), replace=True)
    try:
        for case in manifest['cases']:
            if case['gpu'] != gpu or (directory / f"{case['row']}.json").exists():
                continue
            result = tools.score(case['question'], case['essay'])
            if result.status != 'available':
                raise RuntimeError(f"Original scoring unavailable: {case['row']}: {result.reason}")
            Store(directory).write(f"{case['row']}.json", result)
            print(json.dumps({'original_scored': case['row'], 'gpu': gpu}), flush=True)
    finally:
        tools.close()


def prepare(root, cohort, limit):
    store = Store(root)
    if (root / 'protocol.json').exists():
        return read_json(root / 'protocol.json')
    manifest = read_json(cohort)
    cases = manifest['cases']
    if len(cases) != 30 or len({c['row'] for c in cases}) != 30:
        raise ValueError('Expected the existing frozen 30 unique essays')
    rows = {c['row'] for c in cases}
    gpu_by_row = {}
    for path in sorted(cohort.parent.glob('discovery_gpu*.jsonl')):
        for line in path.read_text().splitlines():
            item = json.loads(line)
            if item['row'] in rows:
                gpu_by_row[item['row']] = item['gpu']
    is_random = manifest.get('sampling') == 'random_without_replacement'
    for c in cases:
        if digest(c['essay']) != c['document_sha256'] or len(c['essay'].strip()) < 600:
            raise ValueError('Frozen input mismatch')
        if is_random:
            c['original_kanana_scorer'] = read_json(root / f"originals/gpu{c['gpu']}/{c['row']}.json")
            if c['original_kanana_scorer']['document_hash'] != c['document_sha256']:
                raise ValueError('Original score text hash mismatch')
        else:
            c['gpu'] = gpu_by_row[c['row']]
    config = Config(backend='live_llm', tools='unavailable', max_turns=6,
                    max_calls=60, budget_usd=.25, seed=manifest.get('seed', 42))
    contract = rubric_contract(config)
    protocol = {
        'created_at': now(), 'mode': 'live', 'cohort_file': str(cohort),
        'cohort_sha256': manifest['cohort_sha256'], 'cohort_file_sha256': digest(cohort.read_text()),
        'rows': [c['row'] for c in cases], 'config': data(config), 'budget_usd': limit,
        'judge_model': 'claude-sonnet-5-5', 'judge_max_output_tokens': 1024,
        'rubric_contract': contract, 'source_hashes': source_hashes(),
        'scoring': 'Eight existing rubric names, integers 1–9 for Sonnet; Kanana expected_digit_k1. No invented grade descriptors.',
        'scale': 'normalized = 100 * (sum_of_8 - 8) / 64; H = 2*K*C/(K+C), H(0,0)=0',
        'failure_policy': 'Score last committed text, or original if none; retain failure flag. No replacement or quality retries.',
        'system_policy': 'Fresh planning with original scores; no intermediate rescoring; at most 6 student turns. Student-only tasks retained separately; no invented answers.',
        'baseline_policy': 'One direct revision of same Q, original and original scores; same revision model/effort/token cap. Format repair only, no best-of.',
        'sampling': {k:manifest[k] for k in ['sampling','seed','eligible_n','dataset_sha256','min_characters'] if k in manifest},
        'limitations': ('Random sample from the existing test file, frozen before scoring; some rows may have been inspected in earlier development. '
            if is_random else 'Purposefully selected development scenarios, not random held-out evidence; ')
            + 'Unequal calls by design; model scores, not human judgments. No outcome-based replacement.',
        'pricing_reference': 'https://platform.claude.com/docs/en/about-claude/pricing',
    }
    store.write('cohort.json', cases)
    store.write('protocol.json', protocol)
    for p in PROMPTS.glob('*.md'):
        target = root / 'frozen_prompts' / p.name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(p.read_bytes())
    return protocol


def get_protocol(root, verify=False):
    p = read_json(root / 'protocol.json')
    if verify and p['source_hashes'] != source_hashes():
        raise ValueError('Evaluation code/prompts changed after freezing; do not mix protocols')
    return p


def input_payload(case):
    return {'question': case['question'], 'document': case['essay'],
            'rubric_scores': case['original_kanana_scorer']['rubric_scores']}


def final_text(state, original):
    return state.current_text if state is not None else original


def generate_case(root, case, protocol):
    row, started = case['row'], time.monotonic()
    case_dir = root / 'cases' / str(row)
    if (case_dir / 'result.json').exists():
        previous=read_json(case_dir / 'result.json')
        if previous['baseline']['status']=='completed' and previous['system']['status']=='completed':
            return previous
        n=len(list(case_dir.glob('result.before_recovery_*.json')))+1
        (case_dir/'result.json').rename(case_dir/f'result.before_recovery_{n}.json')
    config = Config.model_validate(protocol['config'])
    budget = SharedBudget(root / 'budget.json', protocol['budget_usd'])
    baseline_store = Store(case_dir / 'baseline')
    baseline = StudyProvider(config, baseline_store, budget)
    if not (case_dir / 'baseline_result.json').exists():
        result = {'text': case['essay'], 'status': 'failed'}
        try:
            # Technical retries retain all call records and unknown-cost reserves.
            response = baseline.request('baseline_revision', input_payload(case), FullTextSimulation)
            result.update(text=response.text if response.text is not None else case['essay'],
                          status='completed' if response.text is not None else 'cannot_apply',
                          cannot_apply=response.cannot_apply)
        except Exception as exc:
            result['error'] = type(exc).__name__ + ': ' + str(exc)
        finally:
            baseline.close()
        Store(case_dir).write('baseline_result.json', result)
    baseline_result = read_json(case_dir / 'baseline_result.json')
    engine_store = Store(case_dir / 'system')
    provider = StudyProvider(config, engine_store, budget)
    engine = Engine(engine_store.path, config, provider=provider)
    error = None
    try:
        if (engine_store.path / 'manifest.json').exists():
            state = engine_store.load()
        else:
            state = engine.initialize(Input(sample_id=f'test-{row}', question=case['question'], essay=case['essay'],
                rubric_scores=case['original_kanana_scorer']['rubric_scores'], score_source='frozen original Kanana GPU score',
                source={'data_origin': 'real_student', 'reference': case['source']}))
        if state.status=='failed':
            if state.execution.get('next_step')=='review' and (engine_store.path/f'turns/{state.turn:04}/student_response.json').exists():
                state=engine.recover_review(state_version=state.state_version)
            else:state=engine.resume_technical(state_version=state.state_version)
        elif state.status=='stopped' and state.stop_reason=='uncertainty' and state.execution.get('last_step')=='select':
            state=engine.resume_technical(state_version=state.state_version)
        for _ in range(40):
            if state.status in {'failed', 'completed', 'stopped'} or not state.execution.get('next_step'):
                break
            state = engine.advance(state_version=state.state_version)
        else:
            raise RuntimeError('Unexpected number of state transitions')
    except Exception as exc:
        error = type(exc).__name__ + ': ' + str(exc)
    finally:
        provider.close()
        engine.tools.close()
    state = engine_store.load() if (engine_store.path / 'prescription.json').exists() else None
    system = {'text': final_text(state, case['essay']), 'status': state.status if state else 'failed',
              'stop_reason': state.stop_reason if state else None, 'error': error,
              'turns': state.turn if state else 0,
              'goals_met': engine._goals_met(state) if state else False,
              'student_tasks': data(state.student_tasks) if state else [],
              'unresolved_issues': data([i for i in state.issues if i.status not in {'resolved','invalidated'}]) if state else [],
              'completion': state.execution.get('completion') if state and state.execution else None}
    result = {'row': row, 'original': {'text': case['essay'], 'status': 'original'},
              'baseline': baseline_result, 'system': system, 'latency_s': time.monotonic()-started}
    Store(case_dir).write('result.json', result)
    print(json.dumps({'generated': row, 'baseline': baseline_result['status'], 'system': system['status'],
                      'turns': system['turns']}, ensure_ascii=False), flush=True)
    return result


def generate(root, workers):
    protocol = get_protocol(root, verify=True)
    cases = read_json(root / 'cohort.json')
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(generate_case, root, c, protocol) for c in cases]
        for f in as_completed(futures):
            f.result()


def texts(root):
    for case in read_json(root / 'cohort.json'):
        result = read_json(root / 'cases' / str(case['row']) / 'result.json')
        for condition in ['original', 'baseline', 'system']:
            yield case, condition, result[condition]['text']


def judge_payload(question, essay):
    return {'question': question, 'essay': essay}


def judge_one(root, key, payload, protocol):
    directory = root / 'sonnet' / key
    if (directory / 'result.json').exists():
        return
    config = Config.model_validate(protocol['config'])
    bootstrap(config)
    from writing_feedback._compat.config import ModelConfig, load_config
    from writing_feedback._compat.llm.anthropic_transport import AnthropicTransport
    from writing_feedback._compat.eval.costs import token_cost
    import yaml
    legacy = load_config(Path(config.legacy_root) / config.legacy_config)
    rates = yaml.safe_load((Path(config.legacy_root) / 'configs/api_pricing_2026-10-15.yaml').read_text())['models'][protocol['judge_model']]
    names = protocol['rubric_contract']['rubric_names_ko']
    keys = protocol['rubric_contract']['rubric_keys']
    if isinstance(names, list):
        names = dict(zip(keys, names))
    schema = create_model('IndependentRubricScores', __base__=Model,
        **{k: (int, Field(ge=1, le=9, description=names[k])) for k in keys})
    model = ModelConfig(provider='anthropic', model=protocol['judge_model'], temperature=None,
        reasoning_effort='low', thinking_mode='between_tools', max_output_tokens=protocol['judge_max_output_tokens'], timeout_s=180)
    raw = AnthropicTransport(model, Path(legacy.llm.env_file), max_calls=1)
    transport = SharedBudgetTransport(raw, rates, SharedBudget(root / 'budget.json', protocol['budget_usd']))
    prompt = (root / 'frozen_prompts/independent_score.md').read_text()
    record = {'input': payload, 'model': model.model, 'prompt': prompt, 'schema': schema.model_json_schema(),
              'started_at': now(), 'status': 'error', 'scores': None}
    store = Store(directory)
    # A marker prevents a crash from silently buying another evaluation of the same text.
    if (directory / 'request.json').exists():
        store.write('result.json', {**record, 'error': 'Interrupted prior request; score unavailable'})
        return
    store.write('request.json', record)
    started = time.monotonic()
    try:
        output, _ = transport.complete(agent='independent_score', messages=[{'role': 'system', 'content': prompt},
            {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}],
            params=transport.parameters(schema.model_json_schema(), 'independent_score'))
        record['raw_output'] = output
        record['scores'] = data(schema.model_validate_json(output))
        record['status'] = 'available'
    except Exception as exc:
        record['error'] = type(exc).__name__
    finally:
        record.update(usage=raw.last_usage, provider=raw.last_metadata,
                      cost_usd=token_cost(raw.last_usage, rates) if raw.last_usage else None,
                      latency_s=time.monotonic()-started, finished_at=now())
        store.write('result.json', record)
        transport.close()
    print(json.dumps({'sonnet': key[:10], 'status': record['status']}, ensure_ascii=False), flush=True)


def judge(root, workers):
    protocol = get_protocol(root)
    jobs = {digest(c['question']+'\0'+text): judge_payload(c['question'], text) for c, _, text in texts(root)}
    jobs = list(jobs.items())
    random.Random(protocol['config']['seed']).shuffle(jobs)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(judge_one, root, key, payload, protocol) for key, payload in jobs]
        for f in as_completed(futures):
            f.result()


def kanana(root, gpu):
    protocol = get_protocol(root)
    directory = root / f'kanana/gpu{gpu}'
    tools = Tools(Config(tools='native'), directory)
    service = tools._native()
    service.scorer.settings['scorer']['gpu'] = gpu
    native = service.scorer._ensure_backend()
    Store(directory).write('runtime.json', tools.runtime_status(verify_weights=True), replace=True)
    try:
        for case, condition, text in texts(root):
            if case['gpu'] != gpu:
                continue
            if native.fingerprint != case['original_kanana_scorer']['model_or_tool_version']:
                raise ValueError('Scorer fingerprint differs from frozen original')
            key = digest(case['question']+'\0'+text)
            path = directory / f'{key}.json'
            if path.exists():
                continue
            result = case['original_kanana_scorer'] if text == case['essay'] else data(tools.score(case['question'], text))
            Store(directory).write(path.name, {'result': result, 'original_cache_reused': text == case['essay']})
            print(json.dumps({'kanana': case['row'], 'condition': condition, 'status': result['status'], 'gpu': gpu}), flush=True)
    finally:
        tools.close()


def normalized(scores):
    if scores is None:
        return None
    values = list(scores.values()) if isinstance(scores, dict) else list(scores)
    if len(values) != 8 or any(not 1 <= v <= 9 for v in values):
        raise ValueError('Expected eight scores on verified 1–9 scale')
    return 100 * (sum(values)-8)/64


def harmonic(a, b):
    if a is None or b is None:
        return None
    return 0. if a+b == 0 else 2*a*b/(a+b)


def report(root):
    protocol = get_protocol(root)
    results = []
    for case in read_json(root / 'cohort.json'):
        path = root / 'cases' / str(case['row']) / 'result.json'
        if not path.exists():
            continue
        record = read_json(path)
        for condition in ['original', 'baseline', 'system']:
            key = digest(case['question']+'\0'+record[condition]['text'])
            kp = root / f"kanana/gpu{case['gpu']}" / f'{key}.json'
            cp = root / 'sonnet' / key / 'result.json'
            k = read_json(kp)['result'] if kp.exists() else None
            c = read_json(cp) if cp.exists() else None
            ks = [r['score'] for r in k['rubric_scores']] if k and k['status']=='available' else None
            cs = c['scores'] if c and c['status']=='available' else None
            kn, cn = normalized(ks), normalized(cs)
            calls = list((root / 'cases' / str(case['row']) / condition / 'calls').glob('*.json'))
            usage = [read_json(p) for p in calls]
            results.append({'row': case['row'], 'condition': condition, 'status': record[condition]['status'],
                'stop_reason': record[condition].get('stop_reason'),
                'goals_met': record[condition].get('goals_met'),
                'pending_student_tasks': len([t for t in record[condition].get('student_tasks',[]) if not t.get('answer')]),
                'unresolved_issues': len(record[condition].get('unresolved_issues',[])),
                'turns': record[condition].get('turns', 1 if condition=='baseline' else 0),
                'kanana_total_72': sum(ks) if ks else None, 'sonnet_total_72': sum(cs.values()) if cs else None,
                'kanana_100': kn, 'sonnet_100': cn, 'harmonic_100': harmonic(kn, cn),
                'generation_calls': len(calls), 'generation_cost_usd': sum(u.get('cost_usd') or 0 for u in usage),
                'judge_key': key, 'source': case['source']})
    store = Store(root)
    store.write('scores.json', results, replace=True)
    with (root / 'scores.csv').open('w', newline='', encoding='utf-8-sig') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(results[0]) if results else ['row'])
        writer.writeheader(); writer.writerows(results)
    by_row = {(r['row'], r['condition']): r for r in results}
    metrics = ['kanana_100', 'sonnet_100', 'harmonic_100']
    complete = [row for row in protocol['rows'] if all(
        by_row.get((row, condition), {}).get(metric) is not None
        for condition in ['original', 'baseline', 'system'] for metric in metrics)]
    summary = {'scored_triplets': len(complete), 'frozen_n': len(protocol['rows']), 'conditions': {}, 'paired': {}}
    for condition in ['original', 'baseline', 'system']:
        summary['conditions'][condition] = {m: statistics.mean(by_row[(r, condition)][m] for r in complete) if complete else None for m in metrics}
    for metric in metrics:
        diffs = [by_row[(r, 'system')][metric]-by_row[(r, 'baseline')][metric] for r in complete]
        summary['paired'][metric] = {'system_minus_baseline': statistics.mean(diffs) if diffs else None,
            'wins': sum(d>1e-8 for d in diffs), 'ties': sum(abs(d)<=1e-8 for d in diffs), 'losses': sum(d < -1e-8 for d in diffs)}
    if (root / 'budget.json').exists():
        summary['budget'] = read_json(root / 'budget.json')
    summary['system_statuses'] = {s: sum(r['status']==s for r in results if r['condition']=='system') for s in sorted({r['status'] for r in results if r['condition']=='system'})}
    system_rows = [r for r in results if r['condition']=='system']
    summary['goals_met_n'] = sum(r['goals_met'] is True for r in system_rows)
    summary['with_pending_student_tasks_n'] = sum(r['pending_student_tasks']>0 for r in system_rows)
    summary['with_unresolved_issues_n'] = sum(r['unresolved_issues']>0 for r in system_rows)
    summary['execution_and_scoring_complete_n'] = sum(by_row[(row,'system')]['status']=='completed'
        and by_row[(row,'baseline')]['status']=='completed' for row in complete)
    store.write('summary.json', summary, replace=True)
    fmt = lambda v: '미측정' if v is None else f'{v:.2f}'
    lines = ['# 30편 실제 수정 비교', '', f"고정 표본 {len(protocol['rows'])}편 · 세 글 모두 채점 완료 {len(complete)}편.",
        '실제 API·Kanana LoRA 실행 결과이며 mock이 아니다. 원문·일반 LLM·우리 시스템을 각각 독립 채점했다.', '',
        '| 조건 | Kanana /100 | Sonnet /100 | 조화평균 /100 |', '|---|---:|---:|---:|']
    labels = {'original':'원문', 'baseline':'일반 LLM 1회 수정', 'system':'Plan & Revise'}
    for condition in labels:
        lines.append('| '+labels[condition]+' | '+' | '.join(fmt(summary['conditions'][condition][m]) for m in metrics)+' |')
    lines += ['', '조화평균은 각 글에서 먼저 계산한 뒤 평균했다. 점수 1–9의 평균을 (평균−1)/8×100으로 환산했다.',
        'H=2KC/(K+C), K=C=0이면 H=0. 결측값은 0점으로 대체하지 않는다.', '',
        '| 평가자 | 우리 시스템 − 일반 LLM | 승 / 동 / 패 |', '|---|---:|---:|']
    for m in metrics:
        p=summary['paired'][m]
        lines.append(f"| {m} | {fmt(p['system_minus_baseline'])} | {p['wins']} / {p['ties']} / {p['losses']} |")
    lines += ['', '## 완료의 의미', '',
        f"수정·검토·양쪽 채점 완료 {summary['execution_and_scoring_complete_n']}편. 모든 필수 목표 해결 {summary['goals_met_n']}편.",
        f"학생의 추가 답변이 필요한 과제가 남은 글 {summary['with_pending_student_tasks_n']}편, 미해결 이슈가 남은 글 {summary['with_unresolved_issues_n']}편.",
        'completed는 총괄이 검토를 끝내고 결과를 반환했다는 실행 상태다. 과제 해결 여부는 goals_met와 이슈 상태로 별도 기록한다. 기술 오류나 실행 한도 초과는 completed로 처리하지 않는다.',
        f"무작위 추출 정보: {json.dumps(protocol.get('sampling',{}),ensure_ascii=False)}", '']
    lines += ['', '## 편별 점수', '', '| test 행 | 조건 | Kanana /72 | Sonnet /72 | H /100 | 상태 | 호출 |', '|---|---|---:|---:|---:|---|---:|']
    for r in results:
        lines.append(f"| {r['row']} | {labels[r['condition']]} | {fmt(r['kanana_total_72'])} | {fmt(r['sonnet_total_72'])} | {fmt(r['harmonic_100'])} | {r['status']} | {r['generation_calls']} |")
    lines += ['', '## 해석과 재현', '', protocol['limitations'],
        '실패·중단한 실행도 마지막으로 저장된 글(수정 전이면 원문)을 평가했다. 성공한 실행만 골라 평균하지 않았다.',
        '서로 다른 채점기를 같은 척도로 환산해도 사람 평가를 대신하거나 척도 보정을 입증하지 않는다. 채점기별 결과를 우선 확인한다.',
        'Kanana는 기존 LoRA와 원문별 동일 GPU 설정·fingerprint를 사용했다. Sonnet은 문항·글만 보며 조건 이름과 Kanana 점수는 받지 않았다.',
        '기존 루브릭 파일의 8개 항목명·1–9 범위를 사용했다. 세부 등급별 설명은 기존 연결에 없어 새로 만들지 않았다.',
        'protocol.json: 표본·모델·프롬프트 해시·비용 상한. cases/: 원문 및 양쪽 수정 결과와 호출 기록. kanana/, sonnet/: 독립 채점 기록.',
        'scores.csv: 각 조건별 원점수·환산점수·H·호출수·생성 비용. summary.json: 집계와 예산 장부.', '']
    (root / 'report.md').write_text('\n'.join(lines), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False), flush=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('phase', choices=['sample','originals','prepare','generate','judge','kanana','report'])
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--cohort', type=Path)
    p.add_argument('--budget-usd', type=float, default=3.)
    p.add_argument('--workers', type=int, default=4)
    p.add_argument('--gpu', type=int, choices=[0,1], default=0)
    p.add_argument('--seed', type=int, default=20261017)
    p.add_argument('--dataset', type=Path, default=Path(__import__('os').environ.get('LIFT_DATASET', 'data/test.jsonl')))
    a=p.parse_args()
    if a.phase=='sample': sample_random(a.output, a.dataset, a.seed)
    elif a.phase=='originals': score_originals(a.output, a.gpu)
    elif a.phase=='prepare': prepare(a.output, a.cohort, a.budget_usd)
    elif a.phase=='generate': generate(a.output, a.workers)
    elif a.phase=='judge': judge(a.output, a.workers)
    elif a.phase=='kanana': kanana(a.output, a.gpu)
    else: report(a.output)


if __name__=='__main__':
    main()
