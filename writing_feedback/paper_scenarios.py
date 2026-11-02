"""Read-only figure views of selected, recorded model decisions.

Selection is editorial, not a controller policy or a performance evaluation.
No model/tool calls, writes to studies, or invented states occur here.
"""
from pathlib import Path

from .adapters import digest
from .store import read_json


def checked_quote(text, quote):
    if not quote or quote not in text:
        raise ValueError('Figure excerpt does not occur in the referenced document')
    return quote


def initial_case(project, row):
    path = project / f'runs/web/figure-plan-{row}'
    original = read_json(path / 'web_input.json')
    plan = read_json(path / 'initial_plan.json')
    scorer = read_json(path / 'initial_diagnosis.json')['scorer']
    scores = scorer['rubric_scores']
    if scorer['status'] != 'available' or len(scores) != 8 or 'fixture' in scorer['backend']:
        raise ValueError('Figure needs the recorded, complete Kanana score')
    if scorer['document_hash'] != digest(original['essay']) or len(original['essay'].strip()) < 600:
        raise ValueError('Original draft and score do not match')
    # These are excerpts selected from recorded evidence, never new diagnosis.
    if row == 6643:
        quotes = [plan['draft_profile']['evidence'][1]['quote']]
    else:
        quotes = [plan['issues'][0]['evidence'][0]['quote'], plan['issues'][1]['evidence'][1]['quote']]
    return {'row': row, 'question': original['question'], 'original': original['essay'],
        'profile': plan['draft_profile'], 'strategy': plan['strategy'], 'routing': plan['routing'],
        'requirements': plan['requirements'], 'issues': plan['issues'],
        'quotes': [checked_quote(original['essay'], q) for q in quotes],
        'score': {'total': sum(s['score'] for s in scores), 'maximum': 72, 'rubrics': scores},
        'source': str(path.relative_to(project)),
        'source_sha256': digest((path / 'initial_plan.json').read_text())}


def revision_case(project, row=6252):
    study = project / 'runs/random30_20261017'
    case = next(c for c in read_json(study / 'cohort.json') if c['row'] == row)
    path = study / f'cases/{row}/system'
    turns = []
    for folder in sorted((path / 'turns').iterdir()):
        if not folder.is_dir() or not (folder / 'review.json').exists():
            continue
        before, after = read_json(folder / 'before_state.json'), read_json(folder / 'after_state.json')
        feedback, review = read_json(folder / 'feedback.json'), read_json(folder / 'review.json')
        diff = read_json(folder / 'diff.json')
        # Match the displayed evidence to the same feedback item and assessment.
        task = feedback[0]
        assessment = next(a for a in review['assessments'] if a['task_id'] == task['task_id'])
        if int(folder.name) == 1:
            change = diff['changed_sentences'][-1]  # The revised concluding paragraph.
            old_quote = change['before'].split('. ')[0] + '.'
            new_quote = change['after'].split('. ')[1] + '.'
        elif int(folder.name) == 2:
            old_quote = diff['changed_sentences'][0]['before']
            new_quote = assessment['after_evidence'][0]['quote']
        else:
            old_quote = assessment['before_evidence'][0]['quote']
            new_quote = diff['changed_sentences'][-1]['after']
        turns.append({'number': int(folder.name), 'before': before['strategy'], 'after': after['strategy'],
            'feedback': feedback, 'selected_task_id': task['task_id'], 'assessment': assessment,
            'review': review, 'diff': diff,
            'before_text': before['current_text'], 'after_text': after['current_text'],
            'before_quote': checked_quote(before['current_text'], old_quote),
            'after_quote': checked_quote(after['current_text'], new_quote),
            'source': str(folder.relative_to(project)),
            'source_sha256': digest((folder / 'review.json').read_text())})
    if not turns:
        raise FileNotFoundError('No recorded reviews available')
    return {'row': row, 'question': case['question'], 'original': case['essay'],
            'turns': turns, 'default_turn': 2, 'student_role': 'llm_simulator'}


def paper_scenarios(project):
    project = Path(project)
    drafts = [initial_case(project, row) for row in (6643, 7644)]
    if drafts[0]['question'] != drafts[1]['question']:
        raise ValueError('Initial-plan comparison must use the same question')
    return {'mode': 'recorded_live_runs', 'initial': {'question': drafts[0]['question'], 'drafts': drafts},
        'replanning': revision_case(project),
        'note': 'Selected development scenarios. Display summaries/translations are editorial; decisions, scores and excerpts come from saved model runs.'}
