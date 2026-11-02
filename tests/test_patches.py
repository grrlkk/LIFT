import pytest
from writing_feedback.adapters import digest
from writing_feedback.ranking import remap_anchors
from writing_feedback.schemas import Issue, Span, Task, Evidence
from writing_feedback.simulator import Patch, Simulation, apply_patches


def task(text,start=0,end=None):
    end=len(text) if end is None else end
    return Task(task_id='t1',issue_ids=['i1'],student_message='지정한 범위를 수정한다',response_kind='revision',target_outcome='검증',
        allowed_spans=[Span(document_version=0,start=start,end=end,quote=text[start:end])],support_type='direct_task',estimated_effort=1)


def simulation(text,patches,**kwargs):
    return Simulation(base_document_version=kwargs.get('version',0),base_document_hash=kwargs.get('hash',digest(text)),
        patches=[Patch(task_id='t1',start=a,end=b,expected_text=text[a:b],replacement_text=r) for a,b,r in patches])


def test_korean_emoji_crlf_and_outside_unchanged():
    text='먹고 잤다.🙂\r\n나는 컵을 쓴다.\r\n안녕.'
    start=text.index('나는');end=text.index('\r\n안녕')
    s=simulation(text,[(start,end,'나는 컵을 다시 쓴다.')])
    result=apply_patches(text,0,[task(text,start,end)],s)
    assert result=='먹고 잤다.🙂\r\n나는 컵을 다시 쓴다.\r\n안녕.'


@pytest.mark.parametrize('invalid',['hash','version','expected','outside','overlap','same_insert','left_boundary','right_boundary','task'])
def test_patch_rejections(invalid):
    text='가나다라마바사';t=task(text,1,6);s=simulation(text,[(2,3,'새')])
    if invalid=='hash':s.base_document_hash='wrong'
    elif invalid=='version':s.base_document_version=1
    elif invalid=='expected':s.patches[0].expected_text='틀림'
    elif invalid=='outside':s=simulation(text,[(0,2,'밖')])
    elif invalid=='overlap':s=simulation(text,[(1,4,'가'),(3,5,'나')])
    elif invalid=='same_insert':s=simulation(text,[(2,2,'가'),(2,2,'나')])
    elif invalid=='left_boundary':s=simulation(text,[(2,2,'가'),(2,4,'나')])
    elif invalid=='right_boundary':s=simulation(text,[(2,4,'가'),(4,4,'나')])
    elif invalid=='task':s.patches[0].task_id='unknown'
    with pytest.raises(ValueError):apply_patches(text,0,[t],s)


def test_adjacent_replacements_and_single_boundary_insert():
    text='가나다라'
    assert apply_patches(text,0,[task(text)],simulation(text,[(0,2,'앞'),(2,4,'뒤')]))=='앞뒤'
    assert apply_patches(text,0,[task(text,1,3)],simulation(text,[(3,3,'추가')]))=='가나다추가라'


def test_paragraph_restructure_and_repeated_sentence_anchors():
    text='같다.\r\n\r\n서로 다르다.\r\n\r\n같다.'
    replacement='서로 다르다.\r\n\r\n같다.'
    end=text.rindex('\r\n\r\n')
    revised=apply_patches(text,0,[task(text,0,end)],simulation(text,[(0,end,replacement)]))
    assert revised==replacement+'\r\n\r\n같다.'
    start=text.rindex('같다.')
    issue=Issue(id='i',title='끝',category='micro',document_version=0,anchors=[Span(document_version=0,start=start,end=len(text),quote='같다.')],
        evidence=[Evidence(quote='같다.',explanation='끝 문장')],target_outcome='그대로',requirement_ids=[],rubric_ids=[],severity=1,effort=1,depends_on=[],requires_student_input=False)
    remap_anchors([issue],text,revised,1)
    assert issue.anchors[0].document_version==1
    assert revised[issue.anchors[0].start:issue.anchors[0].end]=='같다.'


@pytest.mark.parametrize('text',['먹고 잤다.','나는 반대해.','좋지만 모두에게 맞지는 않아.'])
def test_korean_regression_no_change_is_exact(text):
    # Deterministic preservation regression, NOT a live linguistic-quality test.
    assert apply_patches(text,0,[task(text)],simulation(text,[]))==text
