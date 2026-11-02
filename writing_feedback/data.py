"""Load the user's real JSONL through its existing verified text parser."""
from pathlib import Path
import os
from .adapters import bootstrap, digest
from .schemas import Input

DEFAULT_DATASET = os.environ.get("LIFT_DATASET", str(Path("data") / "test.jsonl"))
MIN_ESSAY_CHARS = 600


def essay_length(text):
    return len(text.strip())


def sample_catalog(config, dataset=DEFAULT_DATASET, min_chars=MIN_ESSAY_CHARS):
    bootstrap(config)
    from writing_feedback._compat.data.loader import iter_source, source_question_essay
    items = []
    for line, row in iter_source(Path(dataset)):
        question, essay = source_question_essay(row)
        count = essay_length(essay)
        if count >= min_chars:
            items.append({'row':line, 'characters':count, 'question':question,
                          'preview':essay.strip()[:100]})
    return {'items':items, 'total':len(items), 'min_essay_chars':min_chars}


def load_sample(config, dataset=DEFAULT_DATASET, row_number=1):
    if row_number < 1:
        raise ValueError("row는 1부터 시작하는 원본 JSONL 행 번호입니다")
    bootstrap(config)
    from writing_feedback._compat.data.loader import iter_source, source_question_essay
    path=Path(dataset).resolve()
    for line,row in iter_source(path):
        if line != row_number:
            continue
        # Do not read system/assistant/reference feedback, human scores, grade,
        # genre or a scenario label into the educational roles.
        question,essay=source_question_essay(row)
        return Input(sample_id=f"{path.stem}-line-{line:06}-{digest(essay)[:12]}",
            question=question,essay=essay,
            source={"data_origin":"real_student","reference":f"{path}#line={line}"})
    raise ValueError(f"입력 JSONL에 유효한 {row_number}행이 없습니다: {path}")
