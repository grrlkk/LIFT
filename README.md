# LIFT

## Learning-Oriented Iterative Writing Feedback Agents

[Paper](paper/LIFT.pdf) | [Prompts](writing_feedback/resources/prompts/) | [Quick Start](#quick-start)

LIFT supports learners in revising their own writing through iterative planning, feedback, and replanning. A Coordinator identifies revision goals, a Feedback agent turns them into actionable tasks, and a shared profile tracks the draft and revision history.

```mermaid
flowchart LR
    D["Writing prompt and draft"] --> C["Coordinator"]
    C -->|"Revision plan"| P["Shared profile"]
    P --> F["Feedback Agent"]
    F -->|"Revision tasks"| L["Learner"]
    L -->|"Revised draft"| C
    C -->|"Review and updated plan"| P
```

## Draft-Adaptive Initial Planning

### Objective

- Match the scope and order of revisions to the current draft
- Distinguish required changes from optional improvements
- Preserve the learner's ideas, intentions, and voice

### Approach

- Extract explicit task requirements from the writing prompt
- Identify revision issues using textual evidence, with rubric scores as supporting information
- Select single-pass revision, staged revision, or no change
- Set the current focus, task count, workload budget, and support format
- Ask the learner for missing personal information rather than inventing it

## Focused Feedback Generation

### Objective

- Translate revision goals into concrete tasks
- Keep the amount of feedback manageable
- Respect dependencies between structural and local revisions

### Approach

- Generate checklist candidates with a target passage, instruction, expected outcome, and estimated effort
- Select tasks according to the current plan and its workload limits
- Exclude resolved, withdrawn, and duplicate items
- Defer dependent edits until the relevant restructuring is complete
- Use direct instructions, questions, hints, sentence starters, or smaller subtasks as appropriate

## Revision Review and Replanning

### Objective

- Distinguish following an instruction from resolving the underlying problem
- Adapt subsequent guidance to the learner's revision
- Keep unresolved issues visible across rounds

### Approach

- Compare the previous and revised drafts with the delivered feedback
- Assess **feedback uptake** and **goal resolution** separately, using before-and-after evidence
- Update existing issues, register new problems, and withdraw unsupported diagnoses
- Adjust the next revision focus, task count, and support format
- End guidance when no further task is warranted or the execution limit is reached

An LLM student simulator is included for experiments. It receives feedback and produces revisions in place of a learner; it is separate from the two tutoring agents.

## Experimental Results

The [manuscript](paper/LIFT.pdf) reports the following rubric scores for initial drafts, feedback-guided revisions, and direct LLM revisions.

| Condition | Kanana | Sonnet | Average |
|:--|--:|--:|--:|
| Initial draft | 59.22 | 52.05 | 55.63 |
| **LIFT (feedback-guided)** | **67.47** | **61.95** | **64.71** |
| Expert (upper bound) | 69.29 | 65.59 | 67.44 |

These are paper-reported results from a 100-essay study. The released evaluation runner reflects an earlier 30-essay experiment; the artifacts needed to reproduce the 100-essay table are not included.

## Quick Start

Python 3.10 or later is required. The offline demo uses synthetic inputs and fixed responses.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'

python -m writing_feedback demo --backend fixture --case all --out runs/demo
python -m pytest -q
```

Use a new output directory for each demo. Tests requiring private student data or recorded study runs are skipped when those files are unavailable.

### Live Feedback

Install the API clients and set your credentials in `.env`:

```bash
python -m pip install -e '.[live]'
cp .env.example .env
```

Provide an `input.json` file with `sample_id`, `question`, and `essay`. Rubric scores are optional.

```bash
python -m writing_feedback start \
  --input input.json --config configs/live.example.json --out runs/my-session

python -m writing_feedback submit \
  --run runs/my-session --revision revised.txt
```

Model, turn, call, and cost limits are configured in [`configs/live.example.json`](configs/live.example.json). The example runs without an external scorer. Optional Kanana scoring requires `tools: native`, a `native_config` YAML file, the FEAK scoring code, and local model weights. The bundled cost estimates retain the pricing snapshot used in the earlier experiments.

### Web Interface

```bash
npm --prefix frontend ci
npm --prefix frontend run build
python -m writing_feedback.web --config configs/live.example.json
```

The paper case-study views read recorded runs from `runs/`. Student texts and study records are not included in the repository.

## Implementation

| Component | Location |
|:--|:--|
| Coordinator and Feedback roles | [`roles.py`](writing_feedback/roles.py) |
| Shared state and revision loop | [`engine.py`](writing_feedback/engine.py) |
| Plans, issues, and review schemas | [`schemas.py`](writing_feedback/schemas.py) |
| Agent prompts | [`resources/prompts/`](writing_feedback/resources/prompts/) |
| Student simulator | [`simulator.py`](writing_feedback/simulator.py) |
| Evaluation | [`evaluation.py`](writing_feedback/evaluation.py) |
| Web interface | [`frontend/`](frontend/) |

Shared text-processing and API utilities are bundled in `writing_feedback/_compat/`. Their source hashes are recorded in `provenance.json`; the FEAK observation module's license is retained in [`third_party/FEAK-Agent-LICENSE`](third_party/FEAK-Agent-LICENSE).

## Related Work

- [FEAK](https://github.com/grrlkk/FEAK): feature-based assessment and evidence-based feedback for Korean writing
- [FEAK-Agent](https://github.com/grrlkk/FEAK-Agent): writing revision with an Orchestrator, a Revision Agent, and a Korean Agent
