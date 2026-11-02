"""Render only saved evidence. No model calls or inferred success."""
import csv
import json
from pathlib import Path
from .store import read_json, read_text


def quote(text):
    return "\n".join("> "+line for line in text.splitlines()) if text else "> (없음)"


def export(directory):
    root=Path(directory);manifest=read_json(root/"manifest.json")
    state=read_json(root/"prescription.json") if (root/"prescription.json").exists() else None
    lines=["# 한국어 글쓰기 피드백 실행 기록", "",
        f"- 원문 출처: {manifest['original_source']['data_origin']}",
        f"- 총괄·피드백: {manifest['feedback_backend']}",f"- 채점 설정: {manifest['scoring_source']}",
        f"- 학생 응답 출처: {', '.join(manifest['student_response_sources']) or '아직 제출 없음'}",
        f"- 정책: {manifest['config']['policy']}; seed: {manifest['seed']}",
        f"- 사람 검토: {manifest['human_review']['status']}; 메모: {manifest['human_review']['notes']}", "",
        "Fixture는 고정된 가짜 모델 응답을 사용한 상태 전이 검증이다. 실제 LLM 판단 능력이나 학생 학습 효과의 근거가 아니다."
        if manifest['feedback_backend']=='fixture' else
        "실제 LLM 호출 기록이다. 시뮬레이터의 수정은 실제 학생 반응이 아니며, 사람 검토 전 교육적 적절성은 미평가다.", ""]
    initial=None
    if not state or not (root/"initial_prescription.json").exists():
        lines += ["초기 계획 미완료. 저장된 입력·checkpoint.json·calls 기록을 확인한다."]
    else:
        initial=read_json(root/"initial_prescription.json")
        lines += ["## 입력과 초기 판단", "",state['meta']['question'],"",quote(read_text(root/"documents/v000.txt")),"",
            f"초기 전략: {initial['strategy']['stage']}, {initial['strategy']['scaffold']}, "
            f"최대 {initial['strategy']['max_items']}개 / 작업량 {initial['strategy']['effort_budget']}, "
            f"실행 한도 {initial['strategy']['max_turns']}회.",initial['strategy']['decision_reason'],"",
            f"지원 방식: {initial['support_profile']['explanation_style']}",
            f"불확실성: {initial['support_profile']['uncertainty']}",""]
        for name,tool in initial['diagnosis'].items():
            if tool is None: continue
            lines.append(f"- {name}: {tool['status']} / {tool['backend']} / {tool.get('reason') or tool.get('model_or_tool_version')}")
            for score in tool['rubric_scores']:
                lines.append(f"  - {score['label']}: {score['score']} ({score['min_score']}–{score['max_score']})")
        if initial.get('draft_profile'):
            p=initial['draft_profile']
            lines += [f"현재 글의 수준: {p['current_level']}",p['summary'],
                      f"지도 방향: {p['teaching_focus']}",
                      f"불확실성: {p['uncertainty']}"]
        if initial.get('routing'):
            route=initial['routing']
            lines += [f"진행 경로: {route['mode']} — {route['reason']}"]
        for c in initial.get('checklist',[]):
            lines.append(f"- 전체 체크리스트 {c['priority']}위 / {c['id']} / {c['category']}: {c['label']}")
        for r in initial['requirements']:
            lines.append(f"- 요구 {r['id']} ({r['source_type']}, {r['satisfaction']}): {r['text']}; 출처 인용: {r['source_quote']}")
        for i in initial['issues']:
            lines.append(f"- 이슈 {i['id']} ({i['category']}): {i['title']}; 목표: {i['target_outcome']}; 선행: {', '.join(i['depends_on']) or '없음'}")
    trace=[]
    for folder in sorted((root/"turns").glob("*")):
        turn=int(folder.name);lines += ["",f"## {turn}턴",""]
        if not (folder/"feedback.json").exists():
            lines += ["학생 과제를 제시하기 전에 중단됨. 후보/선택 기록을 보존함."]
        tasks=read_json(folder/"feedback.json") if (folder/"feedback.json").exists() else []
        selected_name="selection_retry.json" if (folder/"selection_retry.json").exists() else "selection.json"
        selections=read_json(folder/selected_name) if (folder/selected_name).exists() else []
        lines += [f"제시 과제 {len(tasks)}개; 상대 작업량 {sum(t['estimated_effort'] for t in tasks)}.",""]
        for c in selections:
            lines.append(f"- 후보 {c['candidate_id']} ({', '.join(c['issue_ids'])}): {c['decision']} — {c['reason']}")
        for t in tasks:
            lines += ["",f"**{t['task_id']} / {', '.join(t['issue_ids'])} / {t['response_kind']}**",t['student_message'],
                      f"목표: {t['target_outcome']}"]
            for s in t['allowed_spans']:lines += ["",quote(s['quote'])]
        if (folder/"student_response.json").exists():
            response=read_json(folder/"student_response.json")
            lines += ["",f"학생 응답: {response['origin']} / {response['kind']}"]
            if response.get('cannot_apply'):lines.append("수행 불가 이유: "+response['cannot_apply'])
            if response['answer'] is not None:lines += ["",quote(response['answer'])]
            if (folder/"diff.json").exists():
                diff=read_json(folder/"diff.json")
                for change in diff['changed_sentences']:
                    lines += ["","변경 전",quote(change['before']),"변경 후",quote(change['after'])]
                for c in diff.get('layout_changes',[]):lines.append(f"줄바꿈/공백 변화: {c['before']!r} → {c['after']!r}")
                for flag in diff['flags']:lines.append(f"관찰: {flag['kind']} — {flag['reason']}")
        else:lines += ["","학생 응답 대기 중. 반영/해결 판정은 아직 없음."]
        assessments={};changed=False;stage=""
        if (folder/"review.json").exists():
            review=read_json(folder/"review.json");assessments={a['task_id']:a for a in review['assessments']}
            lines += ["","총괄 검토:"]
            for a in review['assessments']:
                lines += [f"- {a['task_id']}: 반영={a['uptake']}, 목표={a['outcome']}. {a['reason']}"]
                for when in ('before','after'):
                    for e in a[when+'_evidence']:
                        lines.append(f"  - {when} 근거: {e['quote'] or '[부재: 검토 범위 기록]'} — {e['explanation']}")
                if a['meaning_or_authorship_concern']:lines.append("  - 의미/저작성 우려: "+a['meaning_or_authorship_concern'])
            lines += [f"다음 판단: {review['next_action']} — {review['reason']}"]
            previous=read_json(folder/'before_state.json') if (folder/'before_state.json').exists() else initial
            existing={i['id'] for i in previous['issues']}
            for i in review['new_or_remaining_issues']:
                lines.append(f"{'기존 이슈 갱신' if i['id'] in existing else '새 이슈'} {i['id']}: {i['title']}")
        if (folder/"after_state.json").exists():
            after=read_json(folder/"after_state.json");h=after['history'][-1]
            b,a=h['strategy_before'],h['strategy_after'];changed=b['plan_version']!=a['plan_version'];stage=a['stage']
            lines += [f"전략: {b['stage']}/{b['scaffold']} → {a['stage']}/{a['scaffold']}; "
                f"개수 {b['max_items']}→{a['max_items']}; 작업량 {b['effort_budget']}→{a['effort_budget']}; "
                f"남은 실행 한도 {b['remaining_turns']}→{a['remaining_turns']}.",
                f"검토의 정책 반영: {h['review_policy_use']}; 상태: {after['status']}; 이유: {after['stop_reason']}"]
        for c in selections:
            for key in c['issue_ids']:
                matches=[t for t in tasks if key in t['issue_ids']] or [None]
                for task in matches:
                    a=assessments.get(task['task_id'],{}) if task else {}
                    trace.append({"run":manifest['run_id'],"turn":turn,"issue_id":key,
                        "task_id":task['task_id'] if task else "","selection":c['decision'],
                        "uptake":a.get('uptake',''),"outcome":a.get('outcome',''),"plan_changed":changed,
                        "stage":stage,"stop_reason":state['stop_reason'] if state else "technical_failure"})
    calls=[read_json(p) for p in sorted((root/"calls").glob("*.json"))]
    lines += ["","## 현재 결과", "", f"호출 기록 {len(calls)}개 (fixture와 실제 API는 상단 출처 참조)."]
    inherited=manifest.get('fork',{}).get('inherited_calls',0)
    if inherited:lines.append(f"그중 {inherited}개는 분기 전에 공유한 호출의 복사본이며 새로 과금된 호출이 아니다.")
    measured=[c['cost_usd'] for c in calls[inherited:] if c.get('cost_usd') is not None]
    if measured:lines.append(f"새 호출의 기록된 비용 추정: ${sum(measured):.8f} (기존 가격표 기준).")
    for n,c in enumerate(calls,1):
        if c['status']!='validated' or c['attempt']:
            lines.append(f"- 호출 {n} {c['role']}: {c['status']}, 복구 시도 {c['attempt']}. {c.get('validation_error') or c.get('error_type') or ''}")
    if state:
        lines += [f"상태: {state['status']}; 종료/보류 이유: {state['stop_reason']}; 제시한 턴 수: {state['turn']}."]
        for i in state['issues']:lines.append(f"- {i['id']}: {i['status']} — {i['target_outcome']}")
        for t in state['student_tasks']:lines.append(f"- 학생 질문 ({t['status']}): {t['question']}")
        for c in state.get('checklist',[]):lines.append(f"- 체크리스트 {c['id']} ({c['status']}): {c['label']}")
        if state.get('execution'):
            lines += ["", "### 처방전의 단계별 갱신", ""]
            for t in state['execution']['transitions']:
                lines.append(f"- {t['step']} / {t['actor']} / v{t['from_version']} → v{t['to_version']}: "
                             f"읽음 {', '.join(t['read_fields'])}; 갱신 {', '.join(t['write_fields']) or '단계 기록'}")
                if t.get("lookup"):
                    lines.append("  - 코드의 JSON 조회: "+", ".join(p["path"] for p in t["lookup"]["paths"])+"; 실제 입력: calls/"+t["lookup"]["call_id"]+".json")
        for tool in (state.get('diagnosis') or {}).values():
            if tool is None: continue
            if tool['status']!='available':lines.append(f"- 도구 {tool['status']}: {tool['reason']}")
        if initial and state['current_document']['version']>0 and state['diagnosis']['scorer']['status']=='available':
            initial_scores={r['rubric_id']:r['score'] for r in initial['diagnosis']['scorer']['rubric_scores']}
            for r in state['diagnosis']['scorer']['rubric_scores']:
                if r['rubric_id'] in initial_scores:lines.append(f"- 관찰 점수 변화 {r['label']}: {initial_scores[r['rubric_id']]} → {r['score']} (학습 효과 지표 아님)")
    lines += ["","실제 학생 자료의 논문 인용은 별도 익명화와 사용 권한 확인이 필요하다.",""]
    (root/"report.md").write_text("\n".join(lines),encoding="utf-8")
    fields=["run","turn","issue_id","task_id","selection","uptake","outcome","plan_changed","stage","stop_reason"]
    with (root/"trace.csv").open("w",encoding="utf-8",newline="") as handle:
        writer=csv.DictWriter(handle,fieldnames=fields);writer.writeheader();writer.writerows(trace)
    return root/"report.md"
