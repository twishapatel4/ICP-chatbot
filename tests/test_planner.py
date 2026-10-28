from icp_chatbot.domain.slots import SLOT_LIST, Tier
from icp_chatbot.domain.state import SessionState, SlotSource, SlotValue
from icp_chatbot.engine.planner import (
    FLOOR_CONFIDENCE,
    PROGRESS_CAP,
    SITE_PROGRESS_CAP,
    enough_for_icp,
    icp_floor_met,
    interview_progress,
    missing_core_slots,
)
from icp_chatbot.enrichment.context import ContextField, SiteContext, to_seed


def known(state, key, confidence=0.9, values=("x",)):
    state.slots[key] = SlotValue(
        values=list(values), confidence=confidence, source=SlotSource.STATED
    )
    return state


def full_site(quotes: int, keys=None) -> SiteContext:
    """A site that says something about every tier A and B field, each backed by `quotes`."""
    keys = keys or [s.key for s in SLOT_LIST if s.tier in (Tier.A, Tier.B)]
    return SiteContext(
        fields=[
            ContextField(
                key=k,
                values=["B2B"] if k == "business_model" else [f"{k} value"],
                evidence=[f"{k} quote {i}" for i in range(quotes)],
            )
            for k in keys
        ]
    )


def test_an_empty_state_has_every_core_field_missing_and_is_not_enough():
    state = SessionState()
    assert missing_core_slots(state)
    assert not icp_floor_met(state) and not enough_for_icp(state)


def test_the_floor_needs_the_product_and_three_customer_facts():
    state = known(SessionState(), "product")
    assert not icp_floor_met(state)
    known(state, "industries")
    known(state, "buyer_roles")
    assert not icp_floor_met(state)
    known(state, "company_size")
    assert icp_floor_met(state)


def test_b2b_or_b2c_alone_is_not_a_customer_fact():
    state = known(known(known(SessionState(), "product"), "business_model"), "industries")
    assert not icp_floor_met(state)


def test_a_weakly_known_field_does_not_count_toward_the_floor():
    state = known(SessionState(), "product", confidence=0.3)
    known(state, "industries")
    known(state, "buyer_roles")
    assert not icp_floor_met(state)


def test_known_core_fields_are_no_longer_missing():
    state = SessionState()
    before = {s.key for s in missing_core_slots(state)}
    known(state, "product")
    assert {s.key for s in missing_core_slots(state)} == before - {"product"}


def test_without_the_interviewers_call_a_third_of_the_core_fields_is_enough():
    state = SessionState()
    for key in [s.key for s in missing_core_slots(state)][:4]:
        known(state, key)
    assert enough_for_icp(state)
    assert not enough_for_icp(SessionState())


def test_the_interviewers_call_decides_but_the_floor_still_applies():
    state = SessionState(agent_enough=True)
    assert not enough_for_icp(state)  # it said enough, but we know nothing
    known(known(known(known(state, "product"), "industries"), "buyer_roles"), "company_size")
    assert enough_for_icp(state)
    state.agent_enough = False
    assert not enough_for_icp(state)


def test_the_product_described_on_their_website_counts_once_they_have_seen_it():
    state = SessionState(answers_received=1)
    for key in ("industries", "buyer_roles", "company_size"):
        known(state, key)
    state.slots["product"] = SlotValue(values=["LMS"], confidence=0.5, source=SlotSource.INFERRED)
    assert not icp_floor_met(state)  # one reply is too early to say they accepted it
    state.answers_received = 2
    assert icp_floor_met(state)
    state.slots["industries"] = SlotValue(values=["x"], confidence=0.5, source=SlotSource.INFERRED)
    assert not icp_floor_met(state)  # a guessed customer fact still never counts


def test_a_thinly_quoted_website_product_still_counts_once_they_have_seen_it():
    # the gate is unchanged by the evidence scale: one quote gives a low score (0.25), but the
    # product was put to them in the opener all the same
    ctx = SiteContext(fields=[ContextField(key="product", values=["LMS"], evidence=["We sell an LMS"])])
    state = SessionState(slots=to_seed(ctx), answers_received=1)
    assert state.slots["product"].confidence < FLOOR_CONFIDENCE
    for key in ("industries", "buyer_roles", "company_size"):
        known(state, key)
    assert not icp_floor_met(state)  # one reply is too early
    state.answers_received = 2
    assert icp_floor_met(state)


def test_site_evidence_alone_never_satisfies_enough_for_icp():
    ctx = full_site(quotes=3)
    for agent_enough in (None, True):
        state = SessionState(slots=to_seed(ctx), answers_received=5, agent_enough=agent_enough)
        assert not enough_for_icp(state)


# the progress bar


def test_an_empty_session_has_no_progress():
    progress = interview_progress(SessionState())
    assert progress.percent == 0 and progress.known == 0 and progress.total > 0


def test_progress_rises_as_must_ask_fields_become_known():
    state = SessionState()
    known(state, "product")
    first = interview_progress(state)
    known(state, "customer_profile")
    known(state, "pain_points")
    second = interview_progress(state)
    assert 0 < first.percent < second.percent
    assert (first.known, second.known) == (1, 3)


def test_a_guess_counts_part_way_and_a_confirmed_answer_counts_fully():
    guessed = known(SessionState(), "product", confidence=0.35)
    confirmed = known(SessionState(), "product", confidence=0.9)
    assert 0 < interview_progress(guessed).percent < interview_progress(confirmed).percent
    assert interview_progress(guessed).known == 0


def test_a_declined_field_counts_as_settled():
    state = SessionState()
    before = interview_progress(state)
    state.skipped.append("pain_points")
    after = interview_progress(state)
    assert after.percent > before.percent and after.known == before.known + 1


def test_progress_waits_below_the_cap_until_the_interview_is_enough():
    state = SessionState()
    for slot in state.slot_defs():
        if state.is_applicable(slot):
            known(state, slot.key)
    state.agent_enough = False
    assert interview_progress(state).percent == PROGRESS_CAP
    state.agent_enough = True
    assert interview_progress(state).percent == 100


# the progress bar with website values


def site_percent(ctx: SiteContext) -> int:
    return interview_progress(SessionState(slots=to_seed(ctx))).percent


def test_an_empty_site_starts_the_bar_at_zero():
    assert site_percent(SiteContext()) == 0


def test_a_site_that_covers_every_field_at_full_evidence_stays_within_the_site_cap():
    assert SITE_PROGRESS_CAP == 0.30
    assert site_percent(full_site(quotes=3)) == 30  # uncapped it would read about 71%
    assert interview_progress(SessionState(slots=to_seed(full_site(quotes=3)))).known == 0


def test_a_richer_site_scores_higher_than_a_poorer_one_up_to_the_cap():
    few = ["product", "industries"]
    more = [*few, "geographies", "pain_points", "buyer_roles"]
    thin, rich = site_percent(full_site(1, few)), site_percent(full_site(3, few))
    wider = site_percent(full_site(3, more))
    assert 0 < thin < rich < wider <= 30
    # past the cap more evidence adds nothing: the bar never reads high from a wordy site
    assert site_percent(full_site(1)) == site_percent(full_site(3)) == 30


def test_a_confirmed_answer_on_top_of_the_site_still_raises_the_bar():
    state = SessionState(slots=to_seed(full_site(quotes=3)))
    site_only = interview_progress(state)
    state.slots["product"] = SlotValue(
        values=["product value"], confidence=0.9, source=SlotSource.CONFIRMED
    )
    confirmed = interview_progress(state)
    assert confirmed.percent > site_only.percent and confirmed.known == site_only.known + 1
    known(state, "pain_points")
    assert interview_progress(state).percent > confirmed.percent
