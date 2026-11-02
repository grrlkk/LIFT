"""Synthetic, scripted harness. Scenario metadata never enters role inputs."""
import json
from pathlib import Path
import shutil
from uuid import uuid4

from .adapters import digest
from .engine import Engine
from .reporting import export
from .schemas import Config
from .store import Store, read_json

FIXTURES=Path(__file__).resolve().parent/"resources/fixtures"


def fixture_config(name):
    return Config(backend="fixture",tools="fixture",fixture_path=str(FIXTURES/f"{name}.json"))


def fork_run(source,destination,*,policy="adaptive",fixture_path=None):
    source,destination=Path(source),Path(destination)
    if destination.exists():raise ValueError("분기 출력 폴더가 이미 존재함")
    src=Store(source)
    with src.lock():
        state=src.load()
        if state.status not in {"awaiting_revision","awaiting_answer"}:raise ValueError("pending 분기점 필요")
        shutil.copytree(source,destination)
    store=Store(destination);manifest=read_json(destination/"manifest.json")
    manifest["fork"]={"parent_run_id":manifest['run_id'],"parent_path":str(source.resolve()),
        "shared_state_hash":digest(json.dumps(state.model_dump(mode="json"),ensure_ascii=False,sort_keys=True)),
        "shared_document_hash":state.current_document.content_hash,
        "shared_feedback_hash":digest(json.dumps([t.model_dump(mode="json") for t in state.pending_feedback],ensure_ascii=False,sort_keys=True)),
        "inherited_calls":len(list((source/"calls").glob("*.json")))}
    manifest["run_id"]=uuid4().hex;manifest["config"]["policy"]=policy
    if fixture_path:manifest["config"]["fixture_path"]=str(fixture_path)
    store.write("manifest.json",manifest,replace=True)
    state.run_id=manifest['run_id'];store.write("prescription.json",state,replace=True)
    return destination


def _continue(path,name):
    fixture=read_json(FIXTURES/f"{name}.json")
    for submission in fixture["submissions"]:
        engine=Engine.reopen(path)
        try:engine.submit(**submission,origin="scripted")
        finally:engine.close()
    return export(path)


def run_demo(out,case="all"):
    out=Path(out)
    if out.exists() and any(out.iterdir()):raise ValueError("데모 폴더가 비어 있지 않음; 기존 실행을 덮어쓰지 않습니다")
    reports=[]
    if case=="comparison":
        engine=Engine(out/"source",fixture_config("B"))
        try:engine.start(read_json(FIXTURES/"B.json")['input'])
        finally:engine.close()
        export(out/"source")
        return [compare_policies(out/"source",read_json(FIXTURES/"C.json")['submissions'][0]['revision'],out,
            fixture_adaptive=FIXTURES/"C.json",fixture_fixed=FIXTURES/"fixed.json")]
    if case in {"all","A"}:
        fixture=read_json(FIXTURES/"A.json");engine=Engine(out/"A",fixture_config("A"))
        try:engine.start(fixture["input"])
        finally:engine.close()
        reports.append(_continue(out/"A","A"))
    if case in {"all","B","C"}:
        fixture=read_json(FIXTURES/"B.json");engine=Engine(out/"B",fixture_config("B"))
        try:engine.start(fixture["input"])
        finally:engine.close()
        if case in {"all","C"}:
            fork_run(out/"B",out/"C",fixture_path=FIXTURES/"C.json")
        if case in {"all","B"}:reports.append(_continue(out/"B","B"))
        else:export(out/"B")
        if case in {"all","C"}:reports.append(_continue(out/"C","C"))
    (out/"report.md").write_text("# Offline fixture 데모\n\n합성 글·고정 응답·scripted 학생 수정이다. 실제 LLM/Kanana 실행 결과가 아니다.\n\n"+
        "\n".join(f"- [{p.parent.name}]({p.relative_to(out)})" for p in reports)+"\n",encoding="utf-8")
    return reports


def compare_policies(source,revision,out,*,fixture_adaptive=None,fixture_fixed=None,origin="scripted"):
    out=Path(out)
    branches={}
    for policy,fixture in (("adaptive",fixture_adaptive),("fixed_plan",fixture_fixed)):
        path=fork_run(source,out/policy,policy=policy,fixture_path=fixture)
        engine=Engine.reopen(path)
        try:
            engine.submit(revision=revision,origin=origin)
        finally:
            engine.close();export(path)
        branches[policy]=read_json(path/"prescription.json")
    manifests=[read_json(out/p/"manifest.json")["fork"] for p in branches]
    common={key:manifests[0][key]==manifests[1][key] for key in
        ("shared_state_hash","shared_document_hash","shared_feedback_hash")}
    common["same_submission_hash"]=branches['adaptive']['submission_hashes'][-1]==branches['fixed_plan']['submission_hashes'][-1]
    if not all(common.values()):raise ValueError("통제 비교의 공통 입력 불일치")
    report={"common_conditions":common,"partial_input_human_review":"not_reviewed","policies":{
        p:{"strategy":v['strategy'],"pending_feedback":v['pending_feedback'],"status":v['status']} for p,v in branches.items()}}
    Store(out).write("comparison.json",report)
    return export_comparison(out)


def export_comparison(out):
    out=Path(out)
    branches={p:read_json(out/p/"prescription.json") for p in ('adaptive','fixed_plan')}
    manifest=read_json(out/'adaptive/manifest.json')
    common=read_json(out/'comparison.json')['common_conditions']
    if not all(common.values()):raise ValueError("기록된 공통 입력 검증 실패")
    lines=["# 동일 수정본의 정책 분기 비교","",
        f"- 원문 출처: {manifest['original_source']['data_origin']}",
        f"- 총괄·피드백: {manifest['feedback_backend']}",
        f"- 채점 출처: {manifest['scoring_source']}",
        f"- 학생 응답 출처: {', '.join(manifest['student_response_sources'])}","",
        "부분 반영 여부의 사람 검토: not_reviewed.",
        "공통 초기 처방전·체크리스트·문서·제출 해시: 모두 일치.","",
        "fixed_plan은 검토를 기록만 하고 초기 목표·순서·설명 정책을 유지한다. 이 구현한 정책과의 비교이며 다른 연구에 대한 주장이 아니다.",""]
    for policy,state in branches.items():
        lines += [f"## {policy}","",f"전략: {state['strategy']['stage']} / {state['strategy']['scaffold']}",""]
        lines += ["- "+t['student_message'] for t in state['pending_feedback']]
    path=out/"report.md";path.write_text("\n".join(lines)+"\n",encoding="utf-8")
    return path
