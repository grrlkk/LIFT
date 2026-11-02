"""Compact model citations; document versions, offsets and quotations are code-owned.

Models choose real sentence IDs and explain judgments. The stored prescription
still contains exact, independently checkable citations. No text is guessed or
matched approximately, and unknown IDs trigger a format repair, not substitution.
"""
from pydantic import Field
from pydantic.json_schema import SkipJsonSchema
from . import schemas as s
from .adapters import units
from .store import data


class Citation(s.Model):
    kind: s.Literal['quote', 'absence'] = 'quote'
    unit_ids: list[str] = Field(description='Input sentence IDs. For absence only, [] means the entire supplied document was examined.')
    explanation: str


class Requirement(s.Requirement):
    evidence: list[Citation]


class Profile(s.DraftProfile):
    document_version: SkipJsonSchema[int] = 0
    evidence: list[Citation]


class Support(s.Support):
    evidence: list[Citation]


class Issue(s.Issue):
    document_version: SkipJsonSchema[int] = 0
    anchors: list[str] = Field(description='Target sentence IDs; several IDs may cover a paragraph.')
    evidence: list[Citation]


class Initial(s.InitialPlan):
    requirements: list[Requirement]
    draft_profile: Profile
    support_profile: Support
    issues: list[Issue]
    strengths: list[Citation]


class Candidate(s.Candidate):
    allowed_spans: list[str] = Field(description='Current sentence IDs identifying the feedback target.')


class AnchorUpdate(s.AnchorUpdate):
    anchors: list[str]


class Proposals(s.Proposals):
    new_issues: list[Issue]
    candidates: list[Candidate]
    anchor_updates: list[AnchorUpdate] = Field(default_factory=list)


class Assessment(s.Assessment):
    before_evidence: list[Citation]
    after_evidence: list[Citation]


class IssueUpdate(s.IssueUpdate):
    evidence: list[Citation]
    anchors: list[str] | None = None


class RequirementUpdate(s.RequirementUpdate):
    evidence: list[Citation]


class Review(s.Review):
    draft_profile: Profile | None = None
    assessments: list[Assessment]
    issue_updates: list[IssueUpdate]
    requirement_updates: list[RequirementUpdate]
    new_or_remaining_issues: list[Issue]


def document_units(text, version):
    return {f'v{version}:{u["id"]}': s.Span(document_version=version,
        start=u['start'], end=u['end'], quote=u['text']) for u in units(text, version)}


def compact_payload(payload):
    """Send text once as numbered units, leaving the original payload for decoding."""
    out = dict(payload)
    out.pop('units', None)
    out.pop('after_units', None)  # Remove the old representation before constructing the new one.
    for field, version_field in [('document', 'document_version'), ('before', 'before_document_version'),
                                  ('after', 'after_document_version')]:
        if field not in payload:
            continue
        out[field+'_units'] = [{'id': key.split(':',1)[1], 'text': span.quote}
            for key, span in document_units(payload[field], payload[version_field]).items()]
        out.pop(field, None)
    # Historical exact citations remain in the stored JSON, not duplicated in
    # every prompt. ID, status, target and explanation suffice for planning.
    def concise(value):
        if isinstance(value, list): return [concise(v) for v in value]
        if not isinstance(value, dict): return value
        if {'document_version', 'start', 'end', 'quote'} <= value.keys():
            return {k: value[k] for k in ('document_version', 'quote')}
        return {k: concise(v) for k, v in value.items() if k not in {'scope', 'rank_key'}}
    for key in ('issues','active_issues','requirements','draft_profile','support_profile','feedback','recent'):
        if key in out: out[key] = concise(out[key])
    return out


def materialize(value, payload, schema):
    """Expand selected IDs against the supplied immutable source documents."""
    after = payload.get('after', payload.get('document'))
    version = payload.get('after_document_version', payload.get('document_version'))
    before = payload.get('before', after)
    before_version = payload.get('before_document_version', version)
    by_version = {version: document_units(after, version), before_version: document_units(before, before_version)}

    def walk(node, text=after, ver=version):
        refs = by_version[ver]
        def spans(ids):
            result=[]
            for key in ids:
                # A bare sentence ID is local to this field's before/after document.
                qualified = f'v{ver}:{key}' if key.startswith('s') else key
                span = refs.get(qualified)
                if span is None:
                    historical = next((pool[key] for pool in by_version.values() if key in pool),None)
                    if historical and text.count(historical.quote)==1:
                        start=text.index(historical.quote)
                        span=s.Span(document_version=ver,start=start,end=start+len(historical.quote),quote=historical.quote)
                if span is None:
                    raise ValueError(f'Unknown or changed sentence ID {key}; use the supplied v{ver}:sN IDs')
                result.append(data(span))
            return result
        if isinstance(node, list): return [walk(item, text, ver) for item in node]
        if not isinstance(node, dict): return node
        if {'unit_ids', 'explanation', 'kind'} <= node.keys():
            chosen = spans(node['unit_ids'])
            if node['kind'] == 'quote' and not chosen:
                raise ValueError('A quote citation needs at least one supplied sentence ID')
            start = min((x['start'] for x in chosen), default=0)
            end = max((x['end'] for x in chosen), default=len(text))
            scope = dict(document_version=ver, start=start, end=end, quote=text[start:end])
            return dict(kind=node['kind'], document_version=ver,
                quote=text[start:end] if node['kind']=='quote' else '',
                explanation=node['explanation'], scope=scope if node['kind']=='absence' else None)
        result = {}
        for key, item in node.items():
            if key in {'anchors', 'allowed_spans'}:
                result[key] = spans(item) if item is not None else None
            elif key == 'before_evidence': result[key] = walk(item, before, before_version)
            elif key == 'document_version': result[key] = ver
            else: result[key] = walk(item, text, ver)
        return result
    return schema.model_validate(walk(data(value)))


def request(provider, role, payload, schema, compact_schema, validate):
    if provider.config.backend != 'live_llm':
        return provider.request(role, payload, schema, validate)
    return provider.request(role, compact_payload(payload), compact_schema, validate,
        transform=lambda value: materialize(value, payload, schema))
