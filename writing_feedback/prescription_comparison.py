"""One-call feedback + revision from the complete, saved initial prescription.

The parent experiment is read-only. Its system outputs and all existing scores
are retained; only this new comparator and its independent scores are generated.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import hashlib
import json
from pathlib import Path
import shutil
import statistics
import time

from pydantic import Field

from .adapters import Tools, digest
from .evaluation import (SharedBudget, StudyProvider, harmonic, judge_one,
                         judge_payload, normalized, now, source_hashes)
from .providers import PROMPTS
from .schemas import Config, Model
from .store import Store, data, read_json


ROLE = 'prescription_baseline_revision'
CONDITION = 'prescription_baseline'


class Feedback(Model):
    target: str
    what: str
    how: str


class FeedbackRevision(Model):
    feedback: list[Feedback]
    text: str = Field(min_length=1)
    cannot_apply: list[str]


def tree_hashes(directory):
    return {str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(directory.rglob('*')) if p.is_file()}


def budget_upper(ledger):
    return (ledger['actual_usd'] + ledger['unknown_upper_usd']
            + sum(p['usd'] for p in ledger['pending'].values()))


def initial_input(parent, case):
    """Use every saved field, without compacting or importing a later state."""
    prescription = read_json(parent / f"cases/{case['row']}/system/initial_prescription.json")
    if not (prescription['current_text'] == prescription['original_text'] == case['essay']
            and prescription['meta']['question'] == case['question']
            and prescription['current_document']['version'] == prescription['turn'] == 0
            and not prescription['history'] and not prescription['latest_review']
            and not prescription['latest_response']):
        raise ValueError('Not an initial, pre-revision prescription')
    return {'question': case['question'], 'document': case['essay'],
            'initial_prescription': prescription}


def verify_parent(root):
    protocol = read_json(root / 'protocol.json')
    if tree_hashes(Path(protocol['parent'])) != read_json(root / 'parent_hashes.json'):
        raise ValueError('Parent experiment changed; retained outputs/scores must be immutable')


def prepare(root, parent, prior_ledgers, cumulative_limit):
    if root.resolve() == parent.resolve() or parent.resolve() in root.resolve().parents:
        raise ValueError('Keep the new comparison outside the immutable parent study')
    if (root / 'protocol.json').exists():
        verify_parent(root)
        return
    previous = read_json(parent / 'protocol.json')
    cases, scores = read_json(parent / 'cohort.json'), read_json(parent / 'scores.json')
    if len(cases) != 30 or len({c['row'] for c in cases}) != 30 or len(scores) != 90:
        raise ValueError('Expected the completed frozen random 30, with all 90 scores')
    for case in cases:
        result = read_json(parent / f"cases/{case['row']}/result.json")
        if result['system']['status'] != 'completed':
            raise ValueError('Parent system execution incomplete')
        initial_input(parent, case)
    ledgers = [parent / 'budget.json', *prior_ledgers]
    if len({p.resolve() for p in ledgers}) != len(ledgers):
        raise ValueError('Duplicate prior ledger')
    costs = [{'path': str(p.resolve()), 'sha256': digest(p.read_text()),
              'upper_usd': budget_upper(read_json(p))} for p in ledgers]
    prior_upper = sum(c['upper_usd'] for c in costs)
    available = cumulative_limit - prior_upper
    if available <= 0:
        raise ValueError('No remaining cumulative budget')
    store = Store(root)
    store.write('parent_hashes.json', tree_hashes(parent))
    store.write('cohort.json', cases)
    # Copy the immutable snapshots byte for byte; all fields reach the LLM.
    for case in cases:
        dst = root / f"cases/{case['row']}/initial_prescription.json"
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(parent / f"cases/{case['row']}/system/initial_prescription.json", dst)
    protocol = {**previous, 'created_at': now(), 'parent': str(parent.resolve()),
        'condition': CONDITION, 'budget_usd': available, 'cumulative_limit_usd': cumulative_limit,
        'prior_costs': costs, 'prior_upper_usd': prior_upper,
        'source_hashes': source_hashes(),
        'baseline_policy': 'Complete saved initial prescription + Q + original; feedback then revision in ONE response. No review or replanning. No outcome-based retry.',
        'system_policy': 'Read-only reuse of all 30 parent system outputs and scores; no system generation or rescoring.',
        'config': {**previous['config'], 'max_calls': 3, 'budget_usd': min(.1, available)},
        'planning_cost_policy': 'Initial controller calls are shared precomputed inputs. New generation cost excludes them; they remain counted in prior cumulative costs.',
        'input_policy': 'Every initial prescription field is supplied unchanged. No later feedback, revision, review, or final score is supplied.',
        'cache_policy': 'Reuse independent scores only for identical Q+NUL+text and the same scorer fingerprint/model/prompt.',
    }
    # Parent technical revisions describe the retained system, not this new run.
    protocol.pop('technical_revisions', None)
    store.write('protocol.json', protocol)
    for name in [ROLE, 'independent_score']:
        dst = root / f'frozen_prompts/{name}.md'
        dst.parent.mkdir(exist_ok=True)
        shutil.copyfile(PROMPTS / f'{name}.md', dst)
    print(json.dumps({'prepared': len(cases), 'available_usd': available,
                      'prior_upper_usd': prior_upper}), flush=True)


def generate_one(root, case, protocol):
    directory = root / f"cases/{case['row']}"
    target = directory / 'result.json'
    if target.exists():
        return read_json(target)
    payload = initial_input(Path(protocol['parent']), case)
    if payload['initial_prescription'] != read_json(directory / 'initial_prescription.json'):
        raise ValueError('Frozen initial prescription changed')
    provider = StudyProvider(Config.model_validate(protocol['config']), Store(directory / 'generation'),
        SharedBudget(root / 'budget.json', protocol['budget_usd']))
    result = {'row': case['row'], 'condition': CONDITION, 'status': 'failed',
              'text': case['essay'], 'feedback': [], 'cannot_apply': []}
    try:
        response = provider.request(ROLE, payload, FeedbackRevision)
        result.update(**data(response), status='completed')
    except Exception as exc:
        result['error'] = type(exc).__name__ + ': ' + str(exc)
    finally:
        provider.close()
    Store(directory).write('result.json', result, replace=True)
    print(json.dumps({'generated': case['row'], 'status': result['status'],
                      'feedback_items': len(result['feedback'])}), flush=True)
    return result


def generate(root, workers):
    protocol = read_json(root / 'protocol.json')
    verify_parent(root)
    if protocol['source_hashes'] != source_hashes():
        raise ValueError('Code/prompts changed after freezing')
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(generate_one, root, c, protocol) for c in read_json(root / 'cohort.json')]
        for future in as_completed(futures):
            future.result()


def ready_cases(root, gpu=None):
    cases = [c for c in read_json(root / 'cohort.json') if gpu is None or c['gpu'] == gpu]
    seen, deadline = set(), time.monotonic() + 1200
    while len(seen) < len(cases):
        for case in cases:
            path = root / f"cases/{case['row']}/result.json"
            if case['row'] not in seen and path.exists():
                result = read_json(path)
                seen.add(case['row'])
                yield case, result
        if len(seen) == len(cases):
            return
        if time.monotonic() > deadline:
            raise RuntimeError('Generation not complete; resume stored work')
        time.sleep(2)


def score_kanana(root, gpu):
    protocol = read_json(root / 'protocol.json')
    parent, directory = Path(protocol['parent']), root / f'kanana/gpu{gpu}'
    tools = Tools(Config(tools='native'), directory)
    try:
        service = tools._native()
        service.scorer.settings['scorer']['gpu'] = gpu
        native = service.scorer._ensure_backend()
        Store(directory).write('runtime.json', tools.runtime_status(verify_weights=True), replace=True)
        for case, revision in ready_cases(root, gpu):
            if native.fingerprint != case['original_kanana_scorer']['model_or_tool_version']:
                raise ValueError('Kanana fingerprint changed')
            text = revision['text']
            key = digest(case['question'] + '\0' + text)
            target, cached = directory / f'{key}.json', parent / f'kanana/gpu{gpu}/{key}.json'
            if target.exists():
                continue
            if cached.exists():
                score = read_json(cached)['result']
                if score['model_or_tool_version'] != native.fingerprint or score['document_hash'] != digest(text):
                    raise ValueError('Cached Kanana input/fingerprint mismatch')
                record = {'result': score, 'reused_from': str(cached)}
            else:
                record = {'result': data(tools.score(case['question'], text))}
            Store(directory).write(target.name, record)
            print(json.dumps({'kanana': case['row'], 'gpu': gpu, 'status': record['result']['status']}), flush=True)
    finally:
        tools.close()


def score_sonnet(root, workers):
    protocol = read_json(root / 'protocol.json')
    parent = Path(protocol['parent'])
    old_protocol = read_json(parent / 'protocol.json')
    old_prompt = parent / 'frozen_prompts/independent_score.md'
    if (old_protocol['judge_model'] != protocol['judge_model'] or
            old_prompt.read_bytes() != (root / 'frozen_prompts/independent_score.md').read_bytes()):
        raise ValueError('Independent judge model/prompt changed')
    seen, futures = set(), []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for case, revision in ready_cases(root):
            payload = judge_payload(case['question'], revision['text'])
            key = digest(case['question'] + '\0' + revision['text'])
            if key in seen:
                continue
            seen.add(key)
            cached, target = parent / f'sonnet/{key}/result.json', root / f'sonnet/{key}/result.json'
            if target.exists():
                continue
            if cached.exists() and read_json(cached)['status'] == 'available':
                record = read_json(cached)
                if record['input'] != payload:
                    raise ValueError('Cached judge input mismatch')
                Store(target.parent).write(target.name, {**record, 'reused_from': str(cached)})
            else:
                futures.append(pool.submit(judge_one, root, key, payload, protocol))
        for future in as_completed(futures):
            future.result()


def report(root):
    protocol, cases = read_json(root / 'protocol.json'), read_json(root / 'cohort.json')
    verify_parent(root)
    parent = Path(protocol['parent'])
    scores = read_json(parent / 'scores.json')  # Preserve every existing numeric value.
    calls, new_rows = [], []
    for case in cases:
        directory = root / f"cases/{case['row']}"
        revision = read_json(directory / 'result.json')
        key = digest(case['question'] + '\0' + revision['text'])
        kanana = read_json(root / f"kanana/gpu{case['gpu']}/{key}.json")['result']
        sonnet = read_json(root / f'sonnet/{key}/result.json')
        if kanana['status'] != 'available' or sonnet['status'] != 'available':
            raise ValueError(f"Missing independent score for {case['row']}")
        if kanana['document_hash'] != digest(revision['text']) or sonnet['input'] != judge_payload(case['question'], revision['text']):
            raise ValueError('Scores do not match the final comparator text')
        usage = [read_json(p) for p in sorted((directory / 'generation/calls').glob('*.json'))]
        expected_input = initial_input(parent, case)
        for call in usage:
            if {k:v for k,v in call['input'].items() if k != 'format_repair'} != expected_input:
                raise ValueError('Generation did not receive the complete original prescription')
        calls.extend(usage)
        ks = [v['score'] for v in kanana['rubric_scores']]
        kn, cn = normalized(ks), normalized(sonnet['scores'])
        new_rows.append({'row': case['row'], 'condition': CONDITION, 'status': revision['status'],
            'stop_reason': None, 'goals_met': None, 'pending_student_tasks': len(revision['cannot_apply']),
            'unresolved_issues': None, 'turns': 1,
            'kanana_total_72': sum(ks), 'sonnet_total_72': sum(sonnet['scores'].values()),
            'kanana_100': kn, 'sonnet_100': cn, 'harmonic_100': harmonic(kn, cn),
            'generation_calls': len(usage), 'generation_cost_usd': sum(c['cost_usd'] or 0 for c in usage),
            'judge_key': key, 'source': case['source']})
    scores += new_rows
    by_row = {(r['row'], r['condition']): r for r in scores}
    metrics = ['kanana_100', 'sonnet_100', 'harmonic_100']
    labels = {'original': '원문 (기존 점수)', 'baseline': '기존 직접 수정 LLM (기존 점수)',
              CONDITION: '최초 처방전 → 피드백·수정 LLM (새 실행)', 'system': '우리 시스템 (기존 점수)'}
    means = {condition: {m: statistics.mean(by_row[c['row'], condition][m] for c in cases) for m in metrics}
             for condition in labels}
    paired = {}
    for metric in metrics:
        diffs = [by_row[c['row'], 'system'][metric] - by_row[c['row'], CONDITION][metric] for c in cases]
        paired[metric] = {'system_minus_prescription_baseline': statistics.mean(diffs),
            'wins': sum(d > 1e-8 for d in diffs), 'ties': sum(abs(d) <= 1e-8 for d in diffs),
            'losses': sum(d < -1e-8 for d in diffs)}
    ledger = read_json(root / 'budget.json')
    total_upper = protocol['prior_upper_usd'] + budget_upper(ledger)
    if total_upper > protocol['cumulative_limit_usd'] or ledger['pending']:
        raise ValueError('Budget not fully settled within cumulative cap')
    summary = {'mode': 'live', 'n': len(cases), 'completed': sum(r['status'] == 'completed' for r in new_rows),
        'conditions': means, 'paired': paired, 'parent_unchanged': True, 'full_initial_input_verified_n': len(cases),
        'generation_calls': len(calls), 'generation_format_or_transport_retries': sum(c['status'] != 'validated' for c in calls),
        'budget': ledger, 'cumulative_upper_usd': total_upper}
    store = Store(root)
    store.write('scores.json', scores, replace=True)
    store.write('summary.json', summary, replace=True)
    with (root / 'scores.csv').open('w', encoding='utf-8-sig', newline='') as out:
        writer = csv.DictWriter(out, fieldnames=list(scores[0])); writer.writeheader(); writer.writerows(scores)
    lines = ['# 최초 처방전을 공유한 1회 수정 비교', '',
        f"동일한 무작위 30편 중 새 비교군 수정·양쪽 채점 완료 {summary['completed']}/30편. 실제 LLM/API·GPU LoRA 실행 결과다.",
        '우리 시스템 수정본과 기존 90개 채점 행은 그대로 재사용했다. 기존 실험의 모든 파일 해시가 실행 전과 동일함을 확인했다.', '',
        '기존 일반 LLM은 문항·원문·원문 Kanana 점수만 받고 바로 수정했다. 새 비교군에는 각 글의 최초 처방전 전체를 추가로 주고, 한 응답 안에서 구체적인 피드백을 먼저 작성한 다음 그 피드백을 반영한 수정본을 받았다.',
        '초기 요구사항·진단·강점·계획·이슈·학생 과제 등 모든 필드를 그대로 제공했다. 초기 체크리스트는 비어 있으며, 시스템의 후속 피드백·수정본·검토·최종 점수는 제공하지 않았다.',
        '초기 처방전은 저장된 총괄 판단을 공유한다. 따라서 “새 수정 호출 1회”는 진단을 포함한 전체 파이프라인이 1회라는 뜻이 아니다. 공유한 초기 진단 비용은 이전 실행 비용에 이미 포함돼 있다.', '',
        '| 조건 | Kanana /100 | Sonnet /100 | 조화평균 /100 |', '|---|---:|---:|---:|']
    for condition, label in labels.items():
        lines.append('| ' + label + ' | ' + ' | '.join(f'{means[condition][m]:.2f}' for m in metrics) + ' |')
    lines += ['', '각 글에서 8개 1–9점의 합 S를 100×(S−8)/64로 환산했다. 글별 H=2KC/(K+C)를 계산한 뒤 30편 평균을 냈다. 채점기에는 문항·수정 글만 주며, 처방전·조건·다른 채점기 점수는 주지 않았다.', '',
        '| 평가자 | 우리 시스템 − 새 비교군 | 승 / 동 / 패 |', '|---|---:|---:|']
    for metric in metrics:
        v = paired[metric]
        lines.append(f"| {metric} | {v['system_minus_prescription_baseline']:.2f} | {v['wins']} / {v['ties']} / {v['losses']} |")
    lines += ['', f"새 생성 호출 {len(calls)}회. 형식·통신 재시도 {summary['generation_format_or_transport_retries']}회. 품질에 따른 재시도나 표본 교체는 하지 않았다.",
        f"추가 비용 상한 ${budget_upper(ledger):.6f}; 이전 실행 포함 누적 상한 ${total_upper:.6f} / ${protocol['cumulative_limit_usd']:.2f}.",
        '점수는 자동 평가 결과이며 사람의 판단을 대신하지 않는다. 같은 개발 데이터에서 비교 조건을 변경한 후속 실험이다. 초기 계획의 정보량을 맞춘 비교이며 호출량은 다르다.', '',
        '## 편별 점수', '', '| test 행 | 새 비교군 K | 새 비교군 C | 새 비교군 H | 기존 시스템 K | 기존 시스템 C | 기존 시스템 H |', '|---|---:|---:|---:|---:|---:|---:|']
    for case in cases:
        new, system = by_row[case['row'], CONDITION], by_row[case['row'], 'system']
        lines.append(f"| {case['row']} | " + ' | '.join(f'{r[m]:.2f}' for r in [new, system] for m in metrics) + ' |')
    lines += ['', '재현: protocol.json(모델·예산·해시), cases/(초기 처방전·피드백·수정본·원시 호출), kanana/·sonnet/(독립 채점), scores.csv(조건별 점수), work_logs.md(읽을 수 있는 피드백과 수정본).', '']
    (root / 'report.md').write_text('\n'.join(lines), encoding='utf-8')
    with (root / 'work_logs.md').open('w', encoding='utf-8') as out:
        out.write('# 최초 처방전 기반 비교군: 피드백과 수정본\n\n각 글은 한 번의 응답에서 피드백 작성 후 수정했다. 우리 시스템을 재실행하지 않았다.\n\n')
        for case in cases:
            result = read_json(root / f"cases/{case['row']}/result.json")
            out.write(f"## test {case['row']}\n\n문항: {case['question']}\n\n### 원문\n\n{case['essay']}\n\n### 피드백 ({len(result['feedback'])}개)\n\n")
            for i, f in enumerate(result['feedback'], 1):
                out.write(f"{i}. 대상: {f['target']}\n\n   무엇을: {f['what']}\n\n   어떻게: {f['how']}\n\n")
            out.write('### 학생 확인이 필요한 내용\n\n' + ('\n'.join('- ' + x for x in result['cannot_apply']) or '없음') + '\n\n')
            out.write('### 수정본\n\n' + result['text'] + '\n\n')
    print(json.dumps(summary, ensure_ascii=False), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('phase', choices=['prepare', 'generate', 'kanana', 'judge', 'report'])
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--parent', type=Path)
    p.add_argument('--prior-ledger', type=Path, action='append', default=[])
    p.add_argument('--cumulative-limit', type=float, default=3.)
    p.add_argument('--workers', type=int, default=6)
    p.add_argument('--gpu', type=int, choices=[0, 1], default=0)
    a = p.parse_args()
    if a.phase == 'prepare':
        if not a.parent: p.error('--parent is required for prepare')
        prepare(a.output, a.parent, a.prior_ledger, a.cumulative_limit)
    elif a.phase == 'generate': generate(a.output, a.workers)
    elif a.phase == 'kanana': score_kanana(a.output, a.gpu)
    elif a.phase == 'judge': score_sonnet(a.output, a.workers)
    else: report(a.output)


if __name__ == '__main__':
    main()
