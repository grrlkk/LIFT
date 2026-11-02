"""Local research UI. One GPU worker, real engine state, no parallel model loads."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import re
import threading
from typing import Literal
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from pydantic import Field, model_validator
from .adapters import Tools, digest
from .data import DEFAULT_DATASET, MIN_ESSAY_CHARS, essay_length, load_sample, sample_catalog
from .engine import Engine
from .schemas import Config, Input, Model, Prescription, RubricScore
from .store import Store, data, read_json, read_text

STATIC = Path(__file__).with_name('static')
ROOT = Path(__file__).resolve().parent.parent


def now():
    return datetime.now(timezone.utc).isoformat()


class NewRun(Model):
    question: str = Field(min_length=1, max_length=20000)
    essay: str = Field(min_length=1, max_length=100000)
    source_row: int | None = Field(default=None, ge=1)
    rubric_scores: list[RubricScore] = Field(default_factory=list)
    score_source: str | None = None
    score_on_start: bool = False
    rescore: bool = False
    mode: Literal['stepwise_simulator', 'student'] = 'stepwise_simulator'


class NextStep(Model):
    state_version: int = Field(ge=0)


class Submission(Model):
    revision: str | None = Field(default=None, min_length=1, max_length=100000)
    answer: str | None = Field(default=None, min_length=1, max_length=100000)
    state_version: int = Field(ge=0)
    document_version: int = Field(ge=0)

    @model_validator(mode='after')
    def one_response(self):
        if (self.revision is None) == (self.answer is None):
            raise ValueError('수정본 또는 답변 중 하나를 제출하세요.')
        return self


class Conflict(ValueError):
    pass


def review_retry_available(path, state):
    if not state or state['status']!='failed' or (state.get('execution') or {}).get('next_step')!='review':
        return False
    turn=path / 'turns' / f"{state['turn']:04}"
    return (not (turn/'review.json').exists() and bool(state.get('pending_feedback'))
            and all((turn/name).exists() for name in ('student_response.json','diagnosis.json','diff.json')))


class Application:
    def __init__(self, runs, config, *, engine_factory=Engine, tools_factory=Tools, min_essay_chars=MIN_ESSAY_CHARS):
        self.runs = Path(runs).resolve()
        self.runs.mkdir(parents=True, exist_ok=True)
        self.config = config
        self.min_essay_chars = min_essay_chars
        self._catalog = None
        self.engine_factory, self.tools_factory = engine_factory, tools_factory
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='feedback-gpu')
        self.lock = threading.RLock()
        self.jobs = {}
        self.tools = None
        self.tools_config = None
        for path in self.runs.glob('*/web_job.json'):
            job = read_json(path)
            if job['status'] in {'queued', 'running'}:
                job.update(status='failed', stage='interrupted', message='서버가 중단되었습니다. 저장된 기록을 확인하세요.', updated_at=now())
                Store(path.parent).write('web_job.json', job, replace=True)
            self.jobs[path.parent.name] = job

    def path(self, key):
        if not re.fullmatch(r'[a-zA-Z0-9_-]{1,80}', key):
            raise ValueError('올바르지 않은 실행 ID')
        path = self.runs / key
        if path.is_symlink() or not path.resolve().is_relative_to(self.runs):
            raise ValueError('실행 경로 오류')
        if not path.is_dir():
            raise FileNotFoundError('실행을 찾을 수 없습니다.')
        return path

    def status(self):
        return {'model': self.config.model, 'feedback_backend': self.config.backend,
                'scorer_source': self.config.tools, 'features_enabled': False,
                'scorer_loaded': bool(self.tools and self.tools.service),
                'budget_per_run_usd': self.config.budget_usd, 'dataset': Path(DEFAULT_DATASET).name,
                'min_essay_chars':self.min_essay_chars,
                'active_jobs': sum(j['status'] in {'queued', 'running'} for j in self.jobs.values())}

    def catalog(self):
        if self._catalog is None:
            self._catalog = sample_catalog(self.config, min_chars=self.min_essay_chars)
        return self._catalog

    def sample(self, row):
        sample = load_sample(self.config, row_number=row)
        self.check_length(sample.essay)
        return {'row': row, 'sample_id': sample.sample_id, 'question': sample.question,
                'essay': sample.essay, 'characters':essay_length(sample.essay), 'source': f'test.jsonl · {row}행',
                **self.saved_scores(sample)}

    def saved_scores(self, sample):
        # Reuse only actual saved scorer outputs for byte-identical Q and essay.
        for path in sorted(self.runs.glob('*/initial_diagnosis.json'), reverse=True):
            try:
                original=read_json(path.parent/'web_input.json')
                scorer=read_json(path)['scorer']
                if ((original['question'],original['essay'])==(sample.question,sample.essay)
                        and scorer['status']=='available' and scorer['backend'] not in {'provided','fixture'}
                        and scorer['document_hash']==digest(sample.essay)):
                    return {'rubric_scores':scorer['rubric_scores'],
                            'score_source':f"저장된 채점 · {path.parent.name} · {scorer['backend']}"}
            except (OSError,ValueError,KeyError):
                continue
        return {'rubric_scores':[], 'score_source':None}

    def check_length(self, essay):
        count = essay_length(essay)
        if count < self.min_essay_chars:
            raise ValueError(f'원문은 {self.min_essay_chars}자 이상이어야 합니다. 현재 {count}자입니다. (앞뒤 공백 제외, 글 안의 공백 포함)')

    def _job(self, key, **changes):
        with self.lock:
            self.jobs[key].update(**changes, updated_at=now())
            Store(self.path(key)).write('web_job.json', self.jobs[key], replace=True)

    def _queue(self, key, action, payload):
        with self.lock:
            if self.jobs.get(key, {}).get('status') in {'queued', 'running'}:
                raise Conflict('이미 처리 중입니다.')
            self.jobs[key] = {'action': action, 'status': 'queued', 'stage': 'queued',
                              'message': '처리 대기 중', 'created_at': now(), 'updated_at': now()}
            self._job(key)
            self.executor.submit(self._work, key, action, payload)
        return {'id': key, 'status': 'queued'}

    def start(self, payload):
        request = NewRun.model_validate(payload)
        self.check_length(request.essay)
        source = {'data_origin': 'unknown', 'reference': 'web:manual'}
        # Provenance only if the submitted bytes match the real dataset row.
        if request.source_row is not None:
            original = load_sample(self.config, row_number=request.source_row)
            if (original.question, original.essay) == (request.question, request.essay):
                source = data(original.source)
        sample = Input(sample_id='web-' + digest(request.essay)[:12], question=request.question,
                       essay=request.essay, source=source, rubric_scores=request.rubric_scores,
                       score_source=request.score_source, score_on_start=request.score_on_start,rescore=request.rescore)
        key = datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid4().hex[:8]
        path = self.runs / key
        path.mkdir()
        Store(path).write('web_input.json', sample)
        return self._queue(key, 'initialize' if request.mode == 'stepwise_simulator' else 'start', sample)

    def advance(self, key, payload):
        request = NextStep.model_validate(payload)
        with self.lock:
            path = self.path(key)
            if self.jobs.get(key, {}).get('status') in {'queued', 'running'}:
                raise Conflict('이미 처리 중입니다.')
            state = Store(path).load()
            if state.state_version != request.state_version:
                raise Conflict('처방전이 갱신되었습니다. 최신 상태에서 진행하세요.')
            if not state.execution or not state.execution.get('next_step') or state.status in {'completed','stopped','failed'}:
                raise Conflict('진행할 다음 단계가 없습니다.')
            return self._queue(key, 'advance', data(request))

    def recover_review(self, key, payload):
        request=NextStep.model_validate(payload)
        with self.lock:
            path=self.path(key)
            state=read_json(path/'prescription.json')
            if self.jobs.get(key,{}).get('status') in {'queued','running'}:
                raise Conflict('이미 처리 중입니다.')
            if request.state_version!=state['state_version']:
                raise Conflict('처방전이 갱신되었습니다. 현재 화면에서 다시 시도하세요.')
            if not review_retry_available(path,state):
                raise Conflict('재시도할 미완료 총괄 검토가 없습니다.')
            return self._queue(key,'recover_review',data(request))

    def submit(self, key, payload):
        request = Submission.model_validate(payload)
        with self.lock:
            path = self.path(key)
            if self.jobs.get(key, {}).get('status') in {'queued', 'running'}:
                raise Conflict('이미 처리 중입니다.')
            state = Store(path).load()
            if state.state_version != request.state_version or state.current_document.version != request.document_version:
                raise Conflict('새로운 처방전이 있습니다. 화면을 새로고침한 뒤 제출하세요.')
            kind = 'revision' if request.revision is not None else 'answer'
            if state.status != 'awaiting_' + kind:
                raise Conflict('현재 요청된 과제의 제출 형태와 다릅니다.')
            value = request.revision if request.revision is not None else request.answer
            if not value.strip():
                raise ValueError('빈 응답을 제출할 수 없습니다.')
            if digest(kind + '\0' + value) in state.submission_hashes:
                raise Conflict('이미 제출한 응답입니다.')
            return self._queue(key, 'submit', data(request))

    def _work(self, key, action, payload):
        path = self.path(key)
        engine = None
        try:
            self._job(key, status='running', message='글쓰기 지도 시작', stage='received')
            job_config = self.config if action in {'start','initialize'} else Config.model_validate(read_json(path / 'manifest.json')['config'])
            if self.tools is None or self.tools_config != job_config:
                if self.tools: self.tools.close()
                self.tools = self.tools_factory(job_config, self.runs / '.runtime')
                self.tools_config = job_config
            if self.tools.service:
                self.tools.service.scorer.log_path = path / 'native_tools.jsonl'
            engine = self.engine_factory(path, job_config, tools=self.tools,
                progress=lambda stage, message: self._job(key, stage=stage, message=message,
                    turn=getattr(engine.provider, 'context', {}).get('turn', 0)))
            if action == 'start':
                state = engine.start(payload)
            elif action == 'initialize':
                state = engine.initialize(payload)
            elif action == 'advance':
                state = engine.advance(**payload)
            elif action == 'recover_review':
                state = engine.recover_review(**payload)
            else:
                state = engine.submit(**payload)
            self._job(key, status='done', stage=state.status,
                      message='다음 단계를 실행할 수 있습니다.' if state.execution and state.execution.get('next_step') else
                              '이번 과제를 확인하고 응답해 주세요.' if state.pending_feedback else '검토를 마쳤습니다.')
        except Exception as exc:
            # Provider errors are already sanitized. Never expose credentials/tracebacks.
            self._job(key, status='failed', failed_stage=self.jobs[key].get('stage'), stage='failed', error_type=type(exc).__name__,
                      message='처리를 완료하지 못했습니다. 입력과 저장된 호출 기록을 확인하세요.')
        finally:
            if engine:
                engine.provider.close()  # GPU stays warm for the next submission.

    def listing(self):
        result = []
        for path in sorted(self.runs.iterdir(), reverse=True):
            if not path.is_dir() or path.name.startswith('.') or path.is_symlink():
                continue
            source = path / 'web_input.json'
            if not source.exists():
                continue
            original = read_json(source)
            state = read_json(path / 'prescription.json') if (path / 'prescription.json').exists() else None
            job = self.jobs.get(path.name, {})
            result.append({'id': path.name, 'question': original['question'],
                           'characters':essay_length(original['essay']),
                           'source': original['source'], 'status': state['status'] if state else job.get('status'),
                           'job_status': job.get('status'), 'turn': state['turn'] if state else 0,
                           'created_at': job.get('created_at')})
        return result

    def detail(self, key):
        path = self.path(key)
        def read(name, default=None):
            target = path / name
            if not target.exists(): return default
            try:
                return read_json(target)
            except json.JSONDecodeError:
                if self.jobs.get(key, {}).get('status') in {'queued', 'running'}:
                    return default  # An immutable record is still being written.
                raise
        state = read('prescription.json')
        original = read('web_input.json')
        document = Store(path).text(Prescription.model_validate(state)) if state else original['essay']
        events = []
        eventpath = path / 'events.jsonl'
        if eventpath.exists():
            for line in eventpath.read_text(encoding='utf-8').splitlines():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue  # Concurrent append's unfinished last line.
                events.append(event)
        calls = []
        for target in sorted((path / 'calls').glob('*.json')):
            c = read(str(target.relative_to(path)))
            if c is None: continue
            calls.append({'id': target.stem, **{k: c.get(k) for k in [
                'role','backend','model','status','latency_s','cost_usd','attempt','error_type','validation_error',
                'context','started_at','finished_at']}})
        turns = []
        for folder in sorted((path / 'turns').glob('*')):
            if not folder.is_dir(): continue
            prefix = f'turns/{folder.name}/'
            turns.append({'turn': int(folder.name), 'feedback': read(prefix+'feedback.json', []),
                          'selection': read(prefix+'selection_retry.json', read(prefix+'selection.json')),
                          'candidates': read(prefix+'candidates_retry.json', read(prefix+'candidates.json')),
                          'review': read(prefix+'review.json'), 'diff': read(prefix+'diff.json'),
                          'response': read(prefix+'student_response.json'),
                          'diagnosis': read(prefix+'diagnosis.json'),
                          'before_state': read(prefix+'before_state.json'),
                          'pending_state': read(prefix+'pending_state.json'),
                          'after_state': read(prefix+'after_state.json'),
                          'capacity_replan': read(prefix+'capacity_replan.json')})
        manifest = read('manifest.json', {})
        failure = None
        if self.jobs.get(key, {}).get('status') == 'failed':
            last = calls[-1] if calls else None
            names = {'controller_initial':'총괄 초기 진단','controller_review':'총괄 검토',
                     'feedback_propose':'과제 후보 생성','feedback_render':'체크리스트 생성',
                     'student_simulator':'학생 LLM 수정·답변'}
            failure = {'call_id':last['id'] if last else None,
                       'stage':names.get(last['role'],last['role']) if last else self.jobs[key].get('failed_stage','실행'),
                       'reason':(last.get('validation_error') or last.get('error_type')) if last else self.jobs[key].get('error_type','서버 중단'),
                       'attempts':sum(c['role']==last['role'] and c.get('context')==last.get('context') for c in calls) if last else 0}
        return {'id': key, 'input': original, 'document': document, 'prescription': state,
                'failure':failure, 'can_retry_review':review_retry_available(path,state),
                'initial_diagnosis': read('initial_diagnosis.json'),
                'initial_plan': read('initial_plan.json'),
                'initial_prescription': read('initial_prescription.json'),
                'job': self.jobs.get(key), 'events': events, 'turns': turns, 'calls': calls,
                'usage': {'calls': len(calls), 'cost_usd': sum(c['cost_usd'] or 0 for c in calls),
                          'unpriced_calls': sum(c['cost_usd'] is None for c in calls),
                          'budget_usd': manifest.get('config', {}).get('budget_usd', self.config.budget_usd)},
                'provenance': {'feedback_backend': manifest.get('feedback_backend',self.config.backend),
                               'scoring_source': manifest.get('scoring_source',self.config.tools),
                               'features_enabled': False}}

    def call_detail(self, key, call_id):
        if not re.fullmatch(r'\d{4,8}', call_id):
            raise ValueError('올바르지 않은 호출 ID')
        record = read_json(self.path(key) / 'calls' / f'{call_id}.json')
        try:
            output = json.loads(record.get('selected_final_output',record.get('raw_output', 'null')))
        except json.JSONDecodeError:
            output = record.get('raw_output')
        # Allowlist: credentials and transport/provider metadata never reach the UI.
        return {'id': call_id, 'output': output, **{k: record.get(k) for k in [
            'role','model','backend','context','status','attempt','prompt','input',
            'validation_error','error_type','usage','cost_usd','latency_s','started_at','finished_at',
                'citation_resolutions','resolved_output','selected_final_output','lookup']}}

    def close(self):
        # Native scorer owns a SQLite cache bound to the GPU worker's thread.
        if self.tools:
            self.executor.submit(self.tools.close).result()
        self.executor.shutdown(wait=True)


def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code, body, content_type='application/json; charset=utf-8'):
            raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
            try:
                self.end_headers()
                self.wfile.write(raw)
            except (BrokenPipeError, ConnectionResetError):
                pass  # Navigating away is normal; the model job remains active.

        def do_GET(self):
            try:
                url = urlsplit(self.path)
                route = url.path
                if route == '/api/status': return self.send(200, app.status())
                if route == '/api/paper-scenarios':
                    from .paper_scenarios import paper_scenarios
                    return self.send(200, paper_scenarios(app.runs.parent.parent))
                if route == '/api/samples':
                    query = parse_qs(url.query)
                    if 'row' not in query: return self.send(200, app.catalog())
                    row = int(query['row'][0])
                    return self.send(200, app.sample(row))
                if route == '/api/runs': return self.send(200, app.listing())
                call_match = re.fullmatch(r'/api/runs/([^/]+)/calls/(\d{4,8})', route)
                if call_match: return self.send(200, app.call_detail(*call_match.groups()))
                if route.startswith('/api/runs/'):
                    key = route[len('/api/runs/'):]
                    return self.send(200, app.detail(key))
                name = 'index.html' if route == '/' else route.lstrip('/')
                asset = (STATIC / name).resolve()
                if (not asset.is_relative_to(STATIC.resolve()) or not asset.is_file()
                        or asset.suffix not in {'.html','.js','.css','.svg','.woff2','.png','.pdf'}):
                    return self.send(404, {'error': '찾을 수 없는 주소입니다.'})
                mime = mimetypes.guess_type(str(asset))[0] or 'application/octet-stream'
                self.send(200, asset.read_bytes(), mime + ('; charset=utf-8' if asset.suffix in {'.html','.js','.css'} else ''))
            except (ValueError, FileNotFoundError) as exc:
                self.send(404 if isinstance(exc, FileNotFoundError) else 400, {'error': str(exc)})
            except Exception:
                self.send(500, {'error': '저장된 실행을 읽지 못했습니다.'})

        def do_POST(self):
            try:
                origin = self.headers.get('Origin')
                if origin and urlsplit(origin).netloc != self.headers.get('Host'):
                    return self.send(403, {'error': '같은 웹 화면에서 요청하세요.'})
                if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                    return self.send(415, {'error': 'JSON 요청이 필요합니다.'})
                size = int(self.headers.get('Content-Length', 0))
                if not 0 < size <= 600000:
                    return self.send(413, {'error': '입력 크기를 확인하세요.'})
                body = json.loads(self.rfile.read(size))
                route = urlsplit(self.path).path
                if route == '/api/runs': return self.send(202, app.start(body))
                match = re.fullmatch(r'/api/runs/([^/]+)/next', route)
                if match: return self.send(202, app.advance(match[1], body))
                match = re.fullmatch(r'/api/runs/([^/]+)/retry-review', route)
                if match: return self.send(202, app.recover_review(match[1], body))
                match = re.fullmatch(r'/api/runs/([^/]+)/submit', route)
                if match: return self.send(202, app.submit(match[1], body))
                self.send(404, {'error': '찾을 수 없는 주소입니다.'})
            except Conflict as exc:
                self.send(409, {'error': str(exc)})
            except (ValueError, FileNotFoundError) as exc:
                self.send(400, {'error': str(exc)})
            except Exception:
                self.send(500, {'error': '요청을 처리하지 못했습니다.'})
    return Handler


def main():
    parser = argparse.ArgumentParser(description='처방전 기반 글쓰기 연구 웹 · 로컬 GPU 서버')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--runs', default=str(ROOT / 'runs/web'))
    parser.add_argument('--config', default=str(ROOT / 'configs/local.json'))
    args = parser.parse_args()
    app = Application(args.runs, Config.model_validate(read_json(args.config)))
    server = ThreadingHTTPServer((args.host, args.port), handler_for(app))
    print(f'Writing feedback: http://{args.host}:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        app.close()


if __name__ == '__main__':
    main()
