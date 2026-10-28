import re

from icp_chatbot.domain.slots import SLOT_LIST, Tier
from icp_chatbot.domain.state import SessionState
from icp_chatbot.engine.planner import interview_progress
from icp_chatbot.enrichment.context import (
    ContextField,
    SiteContext,
    clamp,
    site_confidence,
    to_seed,
)


def _field(key: str, values: list[str], quotes: int = 0) -> ContextField:
    return ContextField(key=key, values=values, evidence=[f"quote {i}" for i in range(quotes)])


def test_confidence_grows_with_evidence_and_is_capped():
    got = [site_confidence(_field("industries", ["SaaS"], n)) for n in (1, 2, 3, 6)]
    assert got == [0.25, 0.35, 0.5, 0.5]
    assert site_confidence(_field("industries", [], 3)) == 0
    assert site_confidence(_field("industries", ["SaaS"], 0)) == 0.25


def test_repeated_or_blank_quotes_count_as_one():
    one = site_confidence(_field("industries", ["SaaS"], 1))
    padded = ContextField(key="industries", values=["SaaS"], evidence=["same", " Same ", "", "  "])
    assert site_confidence(padded) == one == 0.25
    two = ContextField(key="industries", values=["SaaS"], evidence=["same", "same", "", "other"])
    assert site_confidence(two) == 0.35


def test_the_seed_quotes_the_first_real_evidence():
    ctx = SiteContext(fields=[ContextField(key="product", values=["LMS"], evidence=["", "  ", "We sell an LMS"])])
    assert to_seed(ctx)["product"].evidence == "We sell an LMS"


def test_unmapped_fields_are_extras_and_not_in_the_seed():
    ctx = SiteContext(fields=[_field("industries", ["SaaS"], 1), _field("awards", ["Best"], 1)])
    assert [f.key for f in ctx.mapped] == ["industries"]
    assert [f.key for f in ctx.extras] == ["awards"]
    assert set(to_seed(ctx)) == {"industries"}


def test_business_model_outside_the_allowed_list_is_dropped():
    ctx = SiteContext(fields=[_field("business_model", ["b2b", "Marketplace"], 1)])
    assert to_seed(ctx)["business_model"].values == ["B2B"]
    assert to_seed(SiteContext(fields=[_field("business_model", ["Marketplace"], 1)])) == {}


def test_empty_context_gives_an_empty_seed():
    assert to_seed(SiteContext()) == {}


def test_a_richer_site_scores_higher_in_the_progress_bar():
    def progress(n: int) -> int:
        ctx = SiteContext(fields=[_field("industries", ["SaaS"], n)] if n else [])
        return interview_progress(SessionState(slots=to_seed(ctx))).percent

    assert progress(4) > progress(1) > progress(0) == 0


# -- what the model may write is bounded ------------------------------------------------------


def test_clamp_bounds_the_number_of_fields_quotes_pages_and_gaps():
    long = "x" * 400
    field = ContextField(
        key="product", values=["LMS"], evidence=[f"q{i}" for i in range(9)],
        pages=[f"https://acme.test/{i}{long}" for i in range(9)],
    )  # fmt: skip
    ctx = SiteContext(
        fields=[field] + [_field(f"extra_{i}", ["v"], 1) for i in range(49)] + [_field("industries", ["SaaS"], 1)],
        gaps=[f"gap {i} {long}" for i in range(25)],
        pages_read=[f"https://acme.test/p{i}" for i in range(25)],
    )
    got = clamp(ctx)
    assert len(got.fields) == 30
    assert [f.key for f in got.fields[:3]] == ["product", "industries", "extra_0"]  # mapped first
    first = got.fields[0]
    assert first.evidence == ["q0", "q1", "q2"]
    assert len(first.pages) == 3 and all(len(p) == 150 for p in first.pages)
    assert len(got.gaps) == 10 and all(len(g) == 150 for g in got.gaps)
    assert got.pages_read == [f"https://acme.test/p{i}" for i in range(10)]


def test_clamp_keeps_a_small_context_as_it_is():
    ctx = SiteContext(
        fields=[ContextField(key="product", values=["LMS"], evidence=["a", "b"], pages=["https://a.test/"])],
        gaps=["company_size"],
        pages_read=["https://a.test/"],
    )
    assert clamp(ctx) == ctx


def test_the_seed_prompt_names_every_quick_mode_field_and_the_caps():
    from icp_chatbot.prompts import SEED_PROMPT

    for slot in SLOT_LIST:
        listed = re.search(rf"\b{slot.key}\b", SEED_PROMPT) is not None
        # tier C is never asked and tier D is detail mode only: those go under keys of its own
        assert listed == (slot.tier in (Tier.A, Tier.B)), slot.key
    assert "at most 3 quotes per field" in SEED_PROMPT
    assert "Page:" in SEED_PROMPT
