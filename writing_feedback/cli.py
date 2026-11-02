import argparse
import json
from pathlib import Path
import sys

from .engine import Engine
from .adapters import Tools
from .data import DEFAULT_DATASET, load_sample
from .reporting import export
from .schemas import Config, Input
from .store import Store, data, read_json, read_text


def show(state):
    print(f"상태: {state.status}; 문서 v{state.current_document.version}; 상태 v{state.state_version}; {state.turn}턴")
    for t in state.pending_feedback:print(f"- [{t.task_id}] {t.student_message}")
    if state.stop_reason:print(f"이유: {state.stop_reason}")


def main():
    parser=argparse.ArgumentParser(description="처방전 기반 한국어 글쓰기 피드백")
    sub=parser.add_subparsers(dest="command",required=True)
    start=sub.add_parser("start");source=start.add_mutually_exclusive_group();source.add_argument("--input");source.add_argument("--dataset")
    start.add_argument("--row",type=int,default=1);start.add_argument("--config",default="configs/local.json");start.add_argument("--out",required=True)
    submit=sub.add_parser("submit");submit.add_argument("--run",required=True)
    group=submit.add_mutually_exclusive_group(required=True);group.add_argument("--revision");group.add_argument("--answer")
    submit.add_argument("--state-version",type=int);submit.add_argument("--document-version",type=int)
    inspect=sub.add_parser("inspect");inspect.add_argument("--run",required=True)
    out=sub.add_parser("export");out.add_argument("--run",required=True);out.add_argument("--format",choices=["markdown"],default="markdown")
    demo=sub.add_parser("demo");demo.add_argument("--case",choices=["all","A","B","C","comparison"],default="all");demo.add_argument("--backend",choices=["fixture","live_llm"],default="live_llm");demo.add_argument("--out",required=True)
    demo.add_argument("--dataset",default=DEFAULT_DATASET);demo.add_argument("--row",type=int,default=1);demo.add_argument("--config",default="configs/local.json")
    sim=sub.add_parser("simulate");sim.add_argument("--run",required=True);sim.add_argument("--behavior",default="제시된 과제만 반영한다");sim.add_argument("--virtual-answer")
    branch=sub.add_parser("compare");branch.add_argument("--run",required=True);branch.add_argument("--revision",required=True);branch.add_argument("--out",required=True)
    smoke=sub.add_parser("live-smoke");source=smoke.add_mutually_exclusive_group();source.add_argument("--source-selection");source.add_argument("--dataset")
    smoke.add_argument("--essay-id");smoke.add_argument("--row",type=int,default=1);smoke.add_argument("--config",default="configs/local.json");smoke.add_argument("--out",required=True)
    check=sub.add_parser("check-scorer");check.add_argument("--dataset",default=DEFAULT_DATASET);check.add_argument("--row",type=int,default=1);check.add_argument("--config",default="configs/local.json");check.add_argument("--out",required=True)
    args=parser.parse_args();engine=None
    try:
        if args.command=="check-scorer":
            config=Config.model_validate(read_json(args.config))
            if config.tools!='native':raise ValueError("GPU 점검에는 native 도구 설정 필요")
            sample=load_sample(config,args.dataset,args.row)
            store=Store(args.out);tools=Tools(config,args.out)
            try:
                with store.lock():
                    document=store.snapshot(sample.essay,0)
                    result=tools.score(sample.question,sample.essay,use_cache=False)
                    runtime=tools.runtime_status(verify_weights=True) if result.status=='available' else None
                    passed=bool(runtime and runtime['cuda_available'] and runtime['model_device'].startswith('cuda:')
                        and runtime['peft_model'] and runtime['active_adapters'] and runtime['nonzero_lora_b_tensors']>0
                        and runtime['enabled_lora_layers']==runtime['lora_layers']>0)
                    store.write('scorer_check.json',{'passed':passed,'source':data(sample.source),'sample_id':sample.sample_id,
                        'document':data(document),'score':data(result),'runtime':runtime,'use_cache':False,'paid_api_calls':0})
                    print(f"Kanana LoRA GPU 점검: {'통과' if passed else '실패'}")
                    if runtime:print(json.dumps(runtime,ensure_ascii=False,indent=2))
                    print('점수:',[r.score for r in result.rubric_scores]);print(store.path/'scorer_check.json')
                    if not passed:raise RuntimeError("채점기 GPU/LoRA 점검 실패; scorer_check.json 확인")
            finally:tools.close()
            return
        if args.command=="demo" and args.backend=="fixture":
            from .demo import run_demo
            for path in run_demo(args.out,args.case):print(path)
            return
        if args.command=="compare":
            from .demo import compare_policies
            print(compare_policies(args.run,read_text(args.revision),args.out));return
        if args.command=="export":
            if (Path(args.run)/'comparison.json').exists():
                from .demo import export_comparison
                print(export_comparison(args.run))
            else:print(export(args.run))
            return
        if args.command in {"live-smoke","demo"}:
            # The harness selects a row; human scores/strata never enter Input.
            config=Config.model_validate(read_json(args.config))
            if config.backend!='live_llm':raise ValueError("live-smoke는 실제 LLM 설정만 허용")
            if args.command=='demo' and args.case!='all':raise ValueError("A/B/C 정답 라벨은 실제 데이터 실행에 사용하지 않습니다. --row로 원본 행을 선택하세요")
            if getattr(args,'source_selection',None):
                rows=read_json(args.source_selection)['essays']
                row=next((e for e in rows if e['essay_id']==args.essay_id),None)
                if row is None:raise ValueError("선택 파일에 없는 essay ID")
                sample=Input(sample_id=row['essay_id'],question=row['prompt'],essay=row['text'],
                    source={'data_origin':'real_student','reference':str(Path(args.source_selection).resolve())})
            else:sample=load_sample(config,args.dataset or DEFAULT_DATASET,args.row)
            engine=Engine(args.out,config);state=engine.start(sample)
            print('초기 학생 과제:',flush=True);show(state);export(args.out)
            if state.status in {'awaiting_revision','awaiting_answer'}:
                from .simulator import simulate
                state=simulate(engine)
            show(state);print(export(args.out));return
        if args.command=="start":
            config=Config.model_validate(read_json(args.config))
            sample=Input.model_validate(read_json(args.input)) if args.input else load_sample(config,args.dataset or DEFAULT_DATASET,args.row)
            engine=Engine(args.out,config);state=engine.start(sample)
        else:
            engine=Engine.reopen(args.run)
            if args.command=="inspect":state=engine.store.load()
            elif args.command=="simulate":
                from .simulator import simulate
                state=simulate(engine,behavior=args.behavior,virtual_answer=read_text(args.virtual_answer) if args.virtual_answer else None)
            else:
                state=engine.submit(revision=read_text(args.revision) if args.revision else None,
                    answer=read_text(args.answer) if args.answer else None,state_version=args.state_version,document_version=args.document_version)
        show(state);print(export(engine.store.path))
    except Exception as exc:
        if engine and (engine.store.path/"manifest.json").exists():
            export(engine.store.path)
        print(f"{type(exc).__name__}: {exc}",file=sys.stderr);sys.exit(1)
    finally:
        if engine:engine.close()
