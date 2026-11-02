"""Offline HTTP/engine integration; fixture responses are not live evidence."""
from contextlib import contextmanager
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time

import pytest

from writing_feedback.adapters import Tools
from writing_feedback.data import DEFAULT_DATASET, load_sample
from writing_feedback.demo import FIXTURES, fixture_config
from writing_feedback.roles import initial_input, review_input
from writing_feedback.schemas import Config, DraftProfile
from writing_feedback.store import Store, data, read_json
from writing_feedback.web import Application, Conflict, handler_for


def wait(app, key):
    end = time.monotonic() + 5
    while app.jobs[key]['status'] in {'queued', 'running'}:
        if time.monotonic() > end: raise AssertionError('worker timeout')
        time.sleep(.01)
    return app.detail(key)


@pytest.fixture
def app(tmp_path):
    instance = Application(tmp_path/'web', fixture_config('A'), min_essay_chars=1)
    yield instance
    instance.close()


def start_fixture(app):
    source = read_json(FIXTURES/'A.json')['input']
    result = app.start({'question':source['question'], 'essay':source['essay'], 'mode':'student'})
    return result['id'], wait(app,result['id'])


def test_web_roundtrip_uses_engine_and_does_not_simulate(app):
    key, detail = start_fixture(app)
    state=detail['prescription']
    assert state['status']=='awaiting_revision'
    assert detail['usage']['calls']==3 and not detail['turns'][0]['response']
    assert detail['provenance']['feedback_backend']=='fixture'
    assert 'features' not in state['diagnosis'] and app.tools.feature_calls==0
    assert [e['stage'] for e in detail['events'] if e['kind']=='progress']==[
        'scoring','diagnosing','proposing','selecting','rendering']
    source=read_json(FIXTURES/'A.json')
    app.submit(key, {'revision':source['submissions'][0]['revision'], 'state_version':state['state_version'],
                     'document_version':0})
    done=wait(app,key)
    assert done['prescription']['status']=='completed'
    assert done['turns'][0]['review']['assessments'][0]['outcome']=='resolved'
    assert done['turns'][0]['response']['origin']=='human'
    assert done['usage']['calls']==4
    assert len(app.listing())==1


def test_conflicting_or_wrong_kind_submission_does_not_start_job(app):
    key,detail=start_fixture(app);state=detail['prescription']
    with pytest.raises(Conflict):
        app.submit(key,{'revision':'내용','state_version':999,'document_version':0})
    with pytest.raises(Conflict):
        app.submit(key,{'answer':'답변','state_version':state['state_version'],'document_version':0})
    assert app.jobs[key]['status']=='done'
    assert not (app.path(key)/'turns/0001/student_response.json').exists()


@pytest.mark.skipif(not Path(DEFAULT_DATASET).is_file(), reason="Requires private LIFT_DATASET")
def test_provenance_requires_matching_dataset_bytes(app):
    sample=app.sample(1)
    assert sample['essay']==load_sample(Config()).essay
    # The worker is suppressed here; these are provenance checks, not an LLM run.
    app.executor.submit=lambda *a,**k:None
    exact=app.start({'question':sample['question'],'essay':sample['essay'],'source_row':1})['id']
    edited=app.start({'question':sample['question'],'essay':sample['essay']+' 변경','source_row':1})['id']
    assert read_json(app.path(exact)/'web_input.json')['source']['data_origin']=='real_student'
    assert read_json(app.path(edited)/'web_input.json')['source']['data_origin']=='unknown'


@pytest.mark.skipif(not Path(DEFAULT_DATASET).is_file(), reason="Requires private LIFT_DATASET")
def test_no_features_in_role_inputs_even_for_legacy_record(app):
    key,detail=start_fixture(app)
    state=Store(app.path(key)).load()
    state.diagnosis.features=state.diagnosis.scorer.model_copy()
    sample=load_sample(Config())
    initial=initial_input(sample,state.diagnosis,app.config,None)
    review=review_input(state,sample.essay,sample.essay,{},state.diagnosis,{},0)
    assert 'diagnosis' not in initial and 'rubric_catalog' in initial
    assert 'current_diagnosis' not in review
    assert 'previous_diagnosis' not in review and 'previous_draft_profile' not in review


def test_draft_profile_persisted_and_given_to_feedback(tmp_path):
    script=read_json(FIXTURES/'A.json')
    text=script['input']['essay']
    profile={'document_version':0,'current_level':'테스트용 현재 글 진단','summary':'fixture',
             'evidence':[{'kind':'quote','document_version':0,'quote':text,'explanation':'테스트 근거'}],
             'score_interpretation':'테스트 점수','teaching_focus':'테스트 지도','uncertainty':'fixture'}
    script['calls'][0]['response']['draft_profile']=profile
    path=tmp_path/'script.json';path.write_text(json.dumps(script,ensure_ascii=False))
    app=Application(tmp_path/'runs',fixture_config('A').model_copy(update={'fixture_path':str(path)}), min_essay_chars=1)
    try:
        key,detail=start_fixture(app)
        assert detail['prescription']['draft_profile']['current_level']==profile['current_level']
        call=read_json(app.path(key)/'calls/0002.json')
        assert call['input']['draft_profile']['current_level']==profile['current_level']
        assert 'diagnosis' not in read_json(app.path(key)/'calls/0001.json')['input']
    finally:app.close()


def test_restart_marks_interrupted_jobs_without_reexecution(tmp_path):
    run=tmp_path/'runs'/'one';run.mkdir(parents=True)
    Store(run).write('web_job.json',{'status':'running','stage':'scoring','action':'start'})
    app=Application(tmp_path/'runs',fixture_config('A'), min_essay_chars=1)
    try:
        assert app.jobs['one']['status']=='failed' and app.jobs['one']['stage']=='interrupted'
        assert app.tools is None
    finally:app.close()


def test_path_traversal_is_rejected(app):
    for key in ['../anything','%2e%2e','a/b','..','.runtime']:
        with pytest.raises((ValueError, FileNotFoundError)):app.path(key)


@contextmanager
def serve(app):
    server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(app))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield server.server_address[1]
    finally:server.shutdown();server.server_close();thread.join()


def test_http_routes_errors_and_same_origin(app):
    with serve(app) as port:
        def request(method,path,body=None,headers=None):
            connection=http.client.HTTPConnection('127.0.0.1',port,timeout=5)
            connection.request(method,path,body=body,headers=headers or {})
            response=connection.getresponse();raw=response.read();connection.close()
            return response.status,raw
        status,raw=request('GET','/')
        assert status==200 and '고쳐쓰기' in raw.decode()
        import re
        script=re.search(r'src="([^"]+\.js)"',raw.decode()).group(1)
        assert request('GET',script)[0]==200
        status,raw=request('GET','/api/samples?row=1')
        if Path(DEFAULT_DATASET).is_file():
            assert status==200 and json.loads(raw)['essay']==load_sample(Config()).essay
        else:
            assert status==404  # A clean checkout does not contain student data.
        assert request('GET','/api/samples?row=0')[0]==400
        assert request('GET','/../../.env')[0]==404
        assert request('POST','/api/runs','{}',{'Content-Type':'application/json','Origin':'https://unrelated.test'})[0]==403
        assert request('POST','/api/runs','{}',{'Content-Type':'text/plain'})[0]==415
        source=read_json(FIXTURES/'A.json')['input']
        status,raw=request('POST','/api/runs',json.dumps({**{k:source[k] for k in ['question','essay']},'mode':'student'}),{'Content-Type':'application/json'})
        assert status==202
        key=json.loads(raw)['id'];wait(app,key)
        status,raw=request('GET','/api/runs/'+key)
        assert status==200 and json.loads(raw)['prescription']['pending_feedback']
        status,raw=request('GET','/api/runs/'+key+'/calls/0001')
        call=json.loads(raw)
        assert status==200 and call['input']['document']==source['essay']
        assert call['output']['issues'] and call['context']=={'turn':0,'phase':'initial'}
        assert 'provider' not in call and 'schema' not in call
        assert request('GET','/assets/../../web.py')[0]==404


def test_native_resources_close_on_their_worker_thread(tmp_path):
    threads=[]
    class ThreadTools(Tools):
        def diagnose(self,*args):
            threads.append(('use',threading.get_ident()))
            return super().diagnose(*args)
        def close(self):threads.append(('close',threading.get_ident()))
    app=Application(tmp_path/'runs',fixture_config('A'),tools_factory=ThreadTools, min_essay_chars=1)
    try:start_fixture(app)
    finally:app.close()
    assert threads[0][0]=='use' and threads[-1][0]=='close'
    assert threads[0][1]==threads[-1][1]!=threading.get_ident()


def test_trace_links_actual_calls_to_current_turn_and_snapshots(app):
    key,detail=start_fixture(app)
    assert detail['initial_plan']['issues']==detail['initial_prescription']['issues']
    assert detail['turns'][0]['pending_state']['pending_feedback']==detail['prescription']['pending_feedback']
    assert [c['context'] for c in detail['calls']]==[
        {'turn':0,'phase':'initial'},{'turn':1,'phase':'feedback'},{'turn':1,'phase':'feedback'}]
    starts=[e for e in detail['events'] if e['kind']=='call_started']
    ends=[e for e in detail['events'] if e['kind']=='call_finished']
    assert len(starts)==len(ends)==3
    for c in detail['calls']:
        call=app.call_detail(key,c['id'])
        assert call['input'] and call['output'] and call['started_at']<=call['finished_at']
        assert call['context']==c['context']


@pytest.mark.skipif(not Path(DEFAULT_DATASET).is_file(), reason="Requires private LIFT_DATASET")
def test_600_character_selection_and_initial_input_policy(tmp_path):
    app=Application(tmp_path/'runs',fixture_config('A'))
    app.executor.submit=lambda *a,**k:None
    try:
        catalog=app.catalog()
        assert catalog['items'] and all(s['characters']>=600 for s in catalog['items'])
        assert catalog['min_essay_chars']==600
        assert app.sample(catalog['items'][0]['row'])['characters']>=600
        with pytest.raises(ValueError,match='600자'):
            app.sample(31)
        with pytest.raises(ValueError,match='599자'):
            app.start({'question':'문항','essay':'  '+'가'*599+'  '})
        assert not list((tmp_path/'runs').iterdir())
        key=app.start({'question':'문항','essay':'가'*600})['id']
        assert app.path(key).exists()
    finally:app.close()


def test_failure_exposes_stage_reason_and_call_without_credentials(tmp_path):
    script=read_json(FIXTURES/'A.json')
    bad=script['calls'][0]
    bad['response']['strengths'][0]['quote']='원문에 없는 문장'
    script['calls']=[bad,bad]
    path=tmp_path/'script.json';path.write_text(json.dumps(script,ensure_ascii=False))
    app=Application(tmp_path/'runs',fixture_config('A').model_copy(update={'fixture_path':str(path)}),min_essay_chars=1)
    try:
        _,detail=start_fixture(app)
        assert detail['job']['status']=='failed'
        assert detail['failure']=={'stage':'총괄 초기 진단','reason':'원문에 없는 근거 인용','call_id':'0002','attempts':2}
        assert 'provider' not in app.call_detail(detail['id'],'0002')
    finally:app.close()
