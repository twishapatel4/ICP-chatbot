"""What was read from a company website, and the evidence-based seed built from it."""

from pydantic import BaseModel, Field

from icp_chatbot.domain.slots import BUSINESS_MODELS, SLOTS, Tier
from icp_chatbot.domain.state import SEED_CONFIDENCE_CAP, SlotSource, SlotValue, normalize_values

MAX_VALUES_PER_SLOT = 5
MAX_VALUE_CHARS = 100
EVIDENCE_LIMIT = 150
MAX_KEY_CHARS = 60
MAX_LABEL_CHARS = 100
# what the model may write, bounded so a wordy site cannot overflow later prompts
MAX_FIELDS = 30
MAX_QUOTES_PER_FIELD = 3
MAX_PAGES_PER_FIELD = 3
MAX_GAPS = 10
MAX_GAP_CHARS = 150
MAX_PAGE_CHARS = 150
MAX_PAGES_READ = 10


class ContextField(BaseModel):
    key: str
    label: str = ""
    section: str = ""
    values: list[str]
    evidence: list[str] = Field(default_factory=list)
    pages: list[str] = Field(default_factory=list)


class SiteContext(BaseModel):
    fields: list[ContextField] = Field(default_factory=list)
    gaps: list[str] = Field(default_factory=list)
    status: str = ""
    pages_read: list[str] = Field(default_factory=list)

    @property
    def mapped(self) -> list[ContextField]:
        return [f for f in self.fields if _is_mapped(f.key)]

    @property
    def extras(self) -> list[ContextField]:
        return [f for f in self.fields if not _is_mapped(f.key)]


def _is_mapped(key: str) -> bool:
    slot = SLOTS.get(key)
    return slot is not None and slot.tier != Tier.C


def site_confidence(field: ContextField) -> float:
    """More independent quotes, more confidence; never above the inferred-value cap. A quote
    repeated (case and spaces aside) or left blank counts once or not at all."""
    if not field.values:
        return 0.0
    quotes = len(normalize_values(field.evidence))
    score = 0.5 if quotes >= 3 else 0.35 if quotes == 2 else 0.25
    return min(score, SEED_CONFIDENCE_CAP)


def clamp(ctx: SiteContext) -> SiteContext:
    """The context with every model-written string cut to a safe length and every list to a safe
    size. Fields that map to a slot are kept ahead of extras when there are too many."""
    fields = [
        f.model_copy(
            update={
                "key": f.key.strip()[:MAX_KEY_CHARS],
                "label": f.label.strip()[:MAX_LABEL_CHARS],
                "values": [v[:MAX_VALUE_CHARS] for v in f.values][:MAX_VALUES_PER_SLOT],
                "evidence": normalize_values([e[:EVIDENCE_LIMIT] for e in f.evidence])[
                    :MAX_QUOTES_PER_FIELD
                ],
                "pages": [p[:MAX_PAGE_CHARS] for p in f.pages][:MAX_PAGES_PER_FIELD],
            }
        )
        for f in ctx.fields
    ]
    fields.sort(key=lambda f: not _is_mapped(f.key))  # stable: the model's order otherwise
    return ctx.model_copy(
        update={
            "fields": fields[:MAX_FIELDS],
            "gaps": [g[:MAX_GAP_CHARS] for g in ctx.gaps][:MAX_GAPS],
            "pages_read": [p[:MAX_PAGE_CHARS] for p in ctx.pages_read][:MAX_PAGES_READ],
        }
    )


def to_seed(ctx: SiteContext) -> dict[str, SlotValue]:
    seed: dict[str, SlotValue] = {}
    for f in ctx.mapped:
        values = [v[:MAX_VALUE_CHARS] for v in normalize_values(f.values)][:MAX_VALUES_PER_SLOT]
        if f.key == "business_model":
            allowed = {m.lower(): m for m in BUSINESS_MODELS}
            values = [allowed[v.lower()] for v in values if v.lower() in allowed]
        if not values:
            continue
        quotes = normalize_values(f.evidence)  # the first real quote, not a blank one
        seed[f.key] = SlotValue(
            values=values,
            confidence=site_confidence(f),
            source=SlotSource.INFERRED,
            evidence=(quotes[0] if quotes else "")[:EVIDENCE_LIMIT],
        )
    return seed
