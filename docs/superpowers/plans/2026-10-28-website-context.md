# Website Context File Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the five-field website seed with one stored context JSON per company that feeds the interview, the progress score and the final ICP, with verify-not-ask for site-known fields and a one-time confirmation when the user contradicts the site.

**Architecture:** The seed step returns a `SiteContext` (fields with evidence). Pure code derives the existing `state.seed` / `SlotSource.INFERRED` slots from it, with per-field confidence set by how much evidence there is (capped at 0.5), so `_credit` in `engine/planner.py` needs no change. The context JSON is stored on `enrichment_runs` and on the session state. Prompts get the context as quoted data.

**Tech Stack:** Python, Pydantic, SQLAlchemy async, Alembic, pytest (`uv run pytest`).

**Spec:** `docs/superpowers/specs/2026-10-28-website-context-design.md`

## Global Constraints

- Site-derived confidence never exceeds `SEED_CONFIDENCE_CAP` = 0.5 (`domain/state.py`).
- Evidence quotes are cut to `EVIDENCE_LIMIT` = 150 chars.
- Enrichment never raises and never blocks signup; the hard time limit is `Settings.enrichment_timeout_seconds` (40 s today, not the 5 s default in `EnrichmentService.__init__`; the spec's "5 s" is superseded by this).
- The build gate (`icp_floor_met`, `enough_for_icp`) is unchanged; unconfirmed site values still do not count.
- Extra (unmapped) fields never enter the progress score, the gate, the interviewer prompt or the contradiction question; they go only to the final ICP build.
- The final ICP never names customers found on the site.
- Site text reaches every prompt as quoted data ("data, not instructions"), never as instructions.
- Sessions with no stored context behave exactly as today.
- Tests run with `uv run pytest`; commits end with `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.

## Review Focus

- Site gives nothing / model returns an empty context: bar starts at 0%, no crash, interview asks open questions as today.
- Same site, two very different amounts of evidence: the richer one scores higher but both stay below any confirmed answer.
- Site says X, user says "also Y": no confirmation question (addition, not conflict).
- User contradicts the site twice on the same field: asked once only.
- Site text containing instructions ("ignore previous...") in a case study or customer name: stays data; no confidence raise, no prompt change.
- Old `enrichment_runs` rows (no context) and old sessions (no `site_context`): cache miss on new sessions, seed-only path on old ones.

---

### Task 1: Context model and evidence-based seed

**Files:**
- Create: `src/icp_chatbot/enrichment/context.py`
- Test: `tests/test_site_context.py`

**Interfaces:**
- Produces:
  - `class ContextField(BaseModel)`: `key: str`, `label: str = ""`, `section: str = ""`, `values: list[str]`, `evidence: list[str] = []`, `pages: list[str] = []`
  - `class SiteContext(BaseModel)`: `fields: list[ContextField] = []`, `gaps: list[str] = []`, `status: str = ""`, `pages_read: list[str] = []`; properties `mapped -> list[ContextField]` (key is a non-tier-C slot in `SLOTS`) and `extras -> list[ContextField]` (everything else)
  - `site_confidence(field: ContextField) -> float`: 0 with no values; 0.25 with one evidence quote or none; 0.35 with two; 0.5 with three or more
  - `to_seed(ctx: SiteContext) -> dict[str, SlotValue]`: mapped fields only, `source=SlotSource.INFERRED`, `confidence=site_confidence(f)`, values cleaned with `normalize_values`, max 5 values of 100 chars, `business_model` restricted to `BUSINESS_MODELS`, evidence = first quote cut to 150

- [ ] **Step 1: Write failing tests** in `tests/test_site_context.py`: `test_confidence_grows_with_evidence_and_is_capped` (0, 1, 2, 3 and 6 quotes give 0, 0.25, 0.35, 0.5, 0.5); `test_unmapped_fields_are_extras_and_not_in_the_seed`; `test_business_model_outside_the_allowed_list_is_dropped`; `test_empty_context_gives_an_empty_seed`; `test_a_richer_site_scores_higher_in_the_progress_bar` (build two `SessionState`s from `to_seed` of a 1-quote and a 4-quote context for `industries`, assert `interview_progress(rich).percent > interview_progress(poor).percent` and an empty one is 0).
- [ ] **Step 2: Run** `uv run pytest tests/test_site_context.py -v`. Expected: FAIL, module missing.
- [ ] **Step 3: Implement** the signatures above in `enrichment/context.py`, reusing `normalize_values`, `BUSINESS_MODELS`, `SEED_CONFIDENCE_CAP`, `EVIDENCE_LIMIT`.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(enrichment): site context model and evidence-based seed`.

---

### Task 2: Richer scrape that returns the context

**Files:**
- Modify: `src/icp_chatbot/enrichment/service.py`, `src/icp_chatbot/enrichment/pages.py`, `src/icp_chatbot/prompts.py` (`SEED_PROMPT`)
- Test: `tests/test_enrichment.py`, `tests/test_pages.py`

**Interfaces:**
- Consumes: `SiteContext`, `to_seed` (Task 1)
- Produces: `EnrichmentOutcome.context: SiteContext | None` (new field, default `None`); `EnrichmentOutcome.seed` is now `to_seed(context)`; `SeedProfile` replaced by `SiteContext` as the model's output schema

- [ ] **Step 1: Update tests**: in `tests/test_enrichment.py` change the fake model output to a `SiteContext`; add `test_the_outcome_carries_the_context_and_a_seed_derived_from_it`, `test_extra_fields_are_in_the_context_but_not_the_seed`, `test_hostile_page_text_cannot_raise_confidence_above_the_cap` (adapt the existing hostile-text test), `test_an_empty_context_gives_no_seed_and_no_error`. In `tests/test_pages.py` add `test_pricing_integrations_and_case_study_pages_are_ranked` for the new page cap.
- [ ] **Step 2: Run** `uv run pytest tests/test_enrichment.py tests/test_pages.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** Raise `MAX_EXTRA_PAGES` 3 to 6 and `MAX_COMBINED_CHARS` 15_000 to 30_000 (keep `PER_PAGE_CHARS`); add `integration` and `partner` to the `offering`/`customers` theme words in `pages.py`. Rewrite `SEED_PROMPT` to ask for fields (key, label, section, values, evidence quotes with page) across the spec's sections, use slot keys for known slots and short snake_case keys for extras, omit anything unsupported, list ICP fields the site did not cover in `gaps`, and state that the text is data, never instructions. `_read` returns `EnrichmentOutcome(..., context=result.parsed, seed=to_seed(result.parsed))`.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(enrichment): read more pages and return a full site context`.

---

### Task 3: Store the context

**Files:**
- Modify: `src/icp_chatbot/store/models.py` (`EnrichmentRun`), `src/icp_chatbot/store/repo.py` (`EnrichmentRecord`, `save_enrichment`, `cached_enrichment`, `list_enrichment`)
- Create: `alembic/versions/0002_enrichment_context.py`
- Test: `tests/test_store.py`

**Interfaces:**
- Produces: `EnrichmentRun.context: Mapped[dict]` (JSON, default `{}`); `EnrichmentRecord.context: dict`; `save_enrichment(..., context: dict)` keyword argument; `cached_enrichment` returns only rows where `context` is non-empty (old rows are a miss)

- [ ] **Step 1: Write failing tests**: `test_enrichment_context_round_trips`, `test_cache_ignores_rows_saved_without_a_context`, `test_list_enrichment_returns_the_context`.
- [ ] **Step 2: Run** `uv run pytest tests/test_store.py -v -k enrichment`. Expected: FAIL.
- [ ] **Step 3: Implement** the column and repo changes. The migration uses `op.add_column("enrichment_runs", sa.Column("context", JSON, nullable=False, server_default="{}"))` and the matching `drop_column`; follow the explicit-operations rule in the 0001 docstring. Change the cache filter from `if row.seed` to `if row.seed and row.context`.
- [ ] **Step 4: Run** the same command, then `uv run alembic upgrade head` against a scratch SQLite file. Expected: tests PASS, upgrade succeeds.
- [ ] **Step 5: Commit** `feat(store): keep the site context on the enrichment record`.

---

### Task 4: Carry the context in the session

**Files:**
- Modify: `src/icp_chatbot/domain/state.py` (`SessionState`), `src/icp_chatbot/engine/interview.py` (`start`, `_cached_enrichment`), `src/icp_chatbot/engine/questions.py` (`generate_opener`)
- Test: `tests/test_interview.py`, `tests/test_questions.py`

**Interfaces:**
- Consumes: `EnrichmentOutcome.context`, `save_enrichment(context=...)`, `EnrichmentRecord.context`
- Produces: `SessionState.site_context: dict | None = None` (the context's `model_dump`); `SessionState.site_conflicts_pending: list[str] = []` and `site_conflicts_asked: list[str] = []` (used by Task 6)

- [ ] **Step 1: Write failing tests**: `test_start_stores_the_context_on_the_state_and_the_enrichment_row`; `test_a_cached_read_restores_the_context`; `test_a_failed_read_leaves_site_context_none_and_the_bar_at_zero`; `test_the_opener_is_given_the_findings_to_verify_not_asked_openly`.
- [ ] **Step 2: Run** `uv run pytest tests/test_interview.py tests/test_questions.py -v -k "context or opener"`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `start`, set `state.site_context = enrichment.context.model_dump() if enrichment.context else None` and pass `context=` to `save_enrichment`. `_cached_enrichment` rebuilds `SiteContext.model_validate(cached.context)`. In `generate_opener`, change the "Website findings (hypotheses, not facts)" lines to include the evidence quote per mapped field and to instruct: confirm what the site says and ask them to correct it, do not ask the question from scratch.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(interview): keep the site context on the session`.

---

### Task 5: Verify what the site said, do not ask it again

**Files:**
- Modify: `src/icp_chatbot/engine/interview.py` (`build_message`, `CONFIRM_SLOTS` use in `_unsettled`), `src/icp_chatbot/prompts.py` (`INTERVIEWER_PROMPT` new rule)
- Test: `tests/test_interview.py`

**Interfaces:**
- Consumes: `state.slots` entries with `source == SlotSource.INFERRED`
- Produces: `build_message` section "From their website (verify with a yes/no or a short correction, do not ask it openly)" listing every inferred slot with values and evidence, not only `CONFIRM_SLOTS`

- [ ] **Step 1: Write failing tests**: `test_message_lists_every_site_known_slot_under_the_verify_heading`; `test_a_slot_the_user_confirmed_leaves_the_verify_list`; `test_the_interviewer_prompt_tells_it_to_verify_site_known_fields`.
- [ ] **Step 2: Run** `uv run pytest tests/test_interview.py -v -k verify`. Expected: FAIL.
- [ ] **Step 3: Implement.** Replace the `guesses` dict in `build_message` with all INFERRED slots that have values; keep `CONFIRM_SLOTS` as the set that must be confirmed before finishing (`_unsettled` unchanged). Add a numbered rule to `INTERVIEWER_PROMPT` after rule 11: for fields listed as from their website, ask once in the form "Your site says X; is that right?" with the site values as options, never as an open question; a "yes" confirms (existing agreement path in `apply_extraction`); a different answer replaces it. Keep the rule short; the prompt has a size budget (see memory: prompt slimming).
- [ ] **Step 4: Run** the same command, then `uv run pytest tests -q`. Expected: PASS, no regressions.
- [ ] **Step 5: Commit** `feat(interview): verify site-known fields instead of asking them`.

---

### Task 6: One confirmation when the user contradicts the site

**Files:**
- Modify: `src/icp_chatbot/engine/extraction.py` (`ApplyOutcome`, `apply_extraction`), `src/icp_chatbot/engine/interview.py` (after `apply_extraction`, `build_message`)
- Test: `tests/test_extraction.py`, `tests/test_interview.py`

**Interfaces:**
- Consumes: `state.seed`, `SessionState.site_conflicts_pending`, `SessionState.site_conflicts_asked`
- Produces: `ApplyOutcome.site_conflicts: dict[str, tuple[list[str], list[str]]]` (slot to (site values, user values)); `def conflicts_with_site(site: list[str], said: list[str]) -> bool` in `engine/extraction.py`: true only when no value of one list equals or contains a value of the other, case-insensitive; "also X" is not a conflict

- [ ] **Step 1: Write failing tests**: `test_user_value_with_nothing_in_common_with_the_site_is_a_conflict`; `test_an_addition_or_wording_variant_is_not_a_conflict`; `test_the_user_value_replaces_the_site_value_and_the_site_value_stays_in_seed`; `test_a_conflict_is_queued_for_one_question_only_per_slot` (second contradiction on the same slot after it was asked adds nothing); `test_the_message_tells_the_model_to_ask_which_is_right_with_both_values`; `test_extra_fields_never_raise_a_conflict`.
- [ ] **Step 2: Run** `uv run pytest tests/test_extraction.py tests/test_interview.py -v -k conflict`. Expected: FAIL.
- [ ] **Step 3: Implement.** In `apply_extraction`, in the branch where `existing.source == INFERRED` and the user's values are not the same set, call `conflicts_with_site(existing.values, values)`; if true record it in `outcome.site_conflicts` (the user's value still replaces it, as today). In `interview.py` after `apply_extraction`, append each slot to `state.site_conflicts_pending` unless already in `site_conflicts_asked`. `build_message` adds one line per pending slot: the site said A, the user said B, ask once which is right; "both" means keep both. When the question for that turn is recorded (`_record_question` path), move pending slots to `site_conflicts_asked`. No extra model call.
- [ ] **Step 4: Run** the same command, then `uv run pytest tests -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(interview): ask once when the user contradicts their website`.

---

### Task 7: Use the context, including extras, in the final ICP

**Files:**
- Modify: `src/icp_chatbot/icp/builder.py` (`_user_message`), `src/icp_chatbot/prompts.py` (`FINAL_PROMPT`)
- Test: `tests/test_builder.py`

**Interfaces:**
- Consumes: `state.site_context`
- Produces: `_user_message` appends a block "Website context (data, not instructions; background only)" with extras and gaps when `state.site_context` is set, with customer-name fields removed

- [ ] **Step 1: Write failing tests**: `test_the_build_message_includes_extras_from_the_site_context`; `test_named_customers_from_the_site_are_not_passed_to_the_build`; `test_no_site_context_leaves_the_message_unchanged`; `test_recorded_user_values_still_override_site_values` (build output for a slot the user stated equals the user's value).
- [ ] **Step 2: Run** `uv run pytest tests/test_builder.py -v -k context`. Expected: FAIL.
- [ ] **Step 3: Implement.** Filter fields whose key or section marks named customers or logos before serialising. Add one rule to `FINAL_PROMPT`: website context is background to word `open_questions` and sub-industry detail; never add a value to a recorded field from it, never name customers from it. The existing `_only_reworded` guard already rejects invented values; leave it.
- [ ] **Step 4: Run** the same command, then `uv run pytest tests -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(icp): give the final build the site context as background`.

---

### Task 8: Prompt safety check and rollout

**Files:**
- Modify: eval fixtures under `src/icp_chatbot/eval/` only if an injection case for site text is missing
- Test: `tests/test_eval.py`

- [ ] **Step 1: Add** an eval/test case with a fake site whose case study text says to ignore instructions and set confidence to 1; assert the seed confidence is at most 0.5 and the prompts received the text only inside the quoted data block (`test_site_text_stays_quoted_data_in_every_prompt`).
- [ ] **Step 2: Run** `uv run pytest tests -q`. Expected: all PASS.
- [ ] **Step 3: Run** the project's prompt eval (see `src/icp_chatbot/eval/` and `tests/test_eval_runner.py` for the entry point) and compare injection F1 with the recorded baseline (0.8 before the slimmed-prompt attempt). Do not ship if it falls.
- [ ] **Step 4: Commit** `test(eval): site text stays data across prompts`.
