# LIFT

Learning-Oriented Iterative Writing Feedback Agents.

LIFT는 학생의 초안에 맞춰 수정 계획과 피드백을 만들고, 학생이 수정한 결과를 검토해 다음 안내를 조정합니다.
논문 PDF: [paper/LIFT.pdf](paper/LIFT.pdf).

## 구조

`초안 → Coordinator 계획 → Feedback 안내 → 학생 수정 → Coordinator 검토·재계획`

- **Coordinator**: 요구사항·이슈·우선순위·수정량을 정하고 수정 결과를 검토합니다.
- **Feedback**: 현재 계획을 구체적인 수정 과제로 만듭니다.
- **Shared profile**: 현재 글, 요구사항, 이슈, 계획, 피드백과 수정 이력을 보관합니다.
- **Student simulator**: 실험에서 학생 수정을 대신하는 도구이며, 세 번째 지도 에이전트가 아닙니다.

FEAK-Agent의 총괄·글수정·한국어 3에이전트 및 과거 RV 파이프라인과 구분되는 프로젝트입니다.

## 설치와 오프라인 데모

Python 3.10 이상을 사용합니다. 합성 입력·고정 응답으로 실행하므로 API 키나 모델이 필요 없습니다.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python -m writing_feedback demo --backend fixture --case all --out runs/demo
python -m pytest -q
```

이미 존재하는 실행 폴더를 덮어쓰지 않습니다. 재실행할 때 새 출력 경로를 지정합니다.
실제 학생 데이터와 저장된 논문 사례를 사용하는 테스트는 해당 자료가 없으면 건너뜁니다.

## 실제 피드백 실행

```bash
python -m pip install -e '.[live]'
cp .env.example .env
# .env에 본인의 API 키를 설정합니다.
python -m writing_feedback start --input input.json --config configs/live.example.json --out runs/my-session
python -m writing_feedback submit --run runs/my-session --revision revised.txt
```

`input.json`은 `sample_id`, `question`, `essay`를 담습니다. `rubric_scores`는 선택 사항입니다.
기본 라이브 예제는 외부 채점기 없이 동작하며, 채점 결과가 없으면 없는 상태로 기록합니다.
모델·호출 수·턴 수·예산은 JSON 설정으로 지정합니다.
포함된 비용표는 기존 실험의 2026-10-15 스냅샷이며 현재 요금표를 보장하지 않습니다.

Kanana 채점은 선택 기능입니다. `tools: native`와 `native_config`로 로컬 YAML 설정을 지정합니다.
이때 FEAK-Agent의 채점 코드, 기존 평가 패키지 및 모델 가중치가 필요하며 Git에 포함하지 않습니다.
외부 설정 구조의 예시는 `writing_feedback/resources/configs/runtime.yaml`에 있습니다.
문장 처리·변경 관찰·API 통신은 내부 `_compat`에 포함되어 있어 Feak_next 설치는 필요 없습니다.

## 웹 화면

```bash
npm --prefix frontend ci
npm --prefix frontend test
npm --prefix frontend run build
python -m writing_feedback.web --config configs/live.example.json
```

논문 사례 화면은 별도 로컬 `runs/` 기록을 읽습니다. 새 clone에는 학생 원문과 실험 기록이 포함되지 않습니다.

## 코드 위치

| 경로 | 역할 |
|---|---|
| `writing_feedback/roles.py` | 총괄·피드백 역할별 입력과 호출 |
| `writing_feedback/engine.py` | 공유 상태와 반복 실행 |
| `writing_feedback/schemas.py` | 요구사항·이슈·계획·검토 스키마 |
| `writing_feedback/resources/prompts/` | 역할별 프롬프트 |
| `writing_feedback/simulator.py` | 실험용 학생 시뮬레이터 |
| `writing_feedback/evaluation.py` | 기존 30편 실험 실행·평가 |
| `writing_feedback/paper_scenarios.py` | 저장된 논문 사례 조회 |
| `writing_feedback/_compat/` | 원래 프로젝트에서 가져온 공통 모듈과 출처 해시 |
| `writing_feedback/resources/fixtures/` | 합성 예제·고정 응답 |
| `frontend/` | React 웹 화면 |

## 재현 범위

이 저장소는 2026-10-17의 로컬 LIFT 구현을 독립 실행 가능한 프로젝트로 정리한 것입니다.
논문의 초기 계획 사례(6643·7644행)와 재계획 사례(6252행)에 대응하는 코드가 있습니다.
로컬 실험 기록은 `random30_20261017`의 30편이며 PDF의 100편 결과와 수치가 다릅니다.
따라서 제출 논문의 표 전체를 재현하는 최종 버전이라고 주장하지 않습니다.
실제 데이터 검증은 `LIFT_DATASET=/path/to/test.jsonl python -m pytest -q`로 별도 실행합니다.

개인 경로·키·데이터·모델·실험 결과는 저장소에서 제외합니다.
FEAK에서 가져온 관찰 코드의 라이선스는 `third_party/FEAK-Agent-LICENSE`에 보존했습니다.
