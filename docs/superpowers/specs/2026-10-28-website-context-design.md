# Website context file: design

## Intent and why

Today the website scrape returns a fixed seed of five fields (`SEEDABLE` in
`src/icp_chatbot/enrichment/service.py`), each at a flat confidence of 0.5. Three problems follow:

- The ICP builder only ever sees five guessed fields, however rich the site is.
- The progress bar starts at 12-15% for any site that scrapes, because five fields at a flat 0.5
  always score about the same. The start number says nothing about how much the site gave.
- When the user says something that differs from the site, the stated value silently replaces the
  inferred one (`apply_extraction`, `engine/extraction.py`). The user is never asked which is right.

Goal: one **context file** per company, built from the website, that carries everything on the
site useful for building an ICP. It is stored as JSON on the enrichment record and used by the
interviewer, the final ICP build and the progress score. When the user contradicts it, the user is
asked once to settle it, and what the user says wins.

## Goals

1. A richer scrape produces one context JSON per company (sections below).
2. The context JSON is stored on the `enrichment_runs` row (new JSON column; `seed` stays).
3. The context feeds: the opener, the interviewer (so it asks about gaps, not about what the site
   already says), and the final ICP build.
4. Progress score from the site is proportional to how much useful evidence was found, and never
   counts as much as a confirmed answer.
5. A user statement that conflicts with the site is raised once, in plain words, and the user's
   answer is taken as correct.

## Non-goals

- No change to the build gate (`icp_floor_met`, `enough_for_icp`). Website guesses still do not
  count toward it.
- No crawling beyond a handful of pages. No login-walled pages, no JavaScript rendering.
- No new user-facing screens. The context file is internal; the profile page already marks
  inferred values.

## Anti-goals (this is a failure even if it technically works)

- A hostile or wrong site deciding the ICP. Site evidence stays below a confirmed user answer.
- A scrape that blocks or slows signup beyond its time box. Enrichment stays optional and never
  raises.
- Asking the user about the same conflict more than once.
- A progress bar that reads high at the start because a site was wordy.

## The context file

One JSON object. Every item carries a short `evidence` quote from the page (cut to the existing
150-char limit) and its source page URL, so each claim can be traced.

Sections (my call on the exact keys; the builder may adjust names but keep the grouping):

- `seller`: what they sell, role they play, how they deliver and charge, value proposition.
- `customers_served`: industries, company sizes, geographies and segments the site says it
  serves; named customers or logos; case studies and testimonials (with the buyer's job title when
  given).
- `buyer_signals`: job titles the site speaks to ("for CFOs"), pain points, promised outcomes.
- `fit_signals`: pricing tiers, minimum plan or deal size, integrations and technology named,
  certifications and compliance, named competitors or comparison pages.
- `gaps`: ICP fields the site said nothing about.
- `meta`: pages read, pages blocked, read status (ok / partial / failed / blocked / skipped).

Named customers and logos are included (my call: they are public on the company's own site, and
they sharpen the ICP most). They are stored only in the context JSON and are never shown back to
the user as their own answers.

The existing `seed` dict keeps being produced, derived from the context, so the interviewer and
state code that already read `state.seed` and `SlotSource.INFERRED` slots keep working.

## Scraping changes (my calls)

- Rank pages for customers, case studies, pricing, integrations and about, and read more than
  today's home page plus 3. The builder picks the new page cap and character budget within
  reason; keep it bounded.
- Raise the time box (today 5 s) enough to read the extra pages and make the model call. It stays
  a hard limit; on timeout the outcome is `failed` and the interview proceeds as today.
- The cache (`cached_enrichment`, keyed by website and age) keeps working and now returns the
  context JSON too. Rows written before this change have no context; they are treated as cache
  misses so the site is read again.

## Scoring from the context

- Each ICP field mapped from the context gets credit by how much evidence supports it: nothing
  found is 0, one vague mention is low, a clear statement is mid, several named cases is the
  ceiling. The exact scale is the builder's call.
- The ceiling for any site-derived credit is the current `SEED_CONFIDENCE_CAP` (0.5), so a site
  can never score as much as a confirmed answer.
- `_credit` in `engine/planner.py` uses the per-field site credit where today it uses the flat
  confidence. Confirmed or stated answers are unchanged.
- A failed or empty scrape starts the bar at 0%, as today.
- The `known` count and the build gate keep ignoring unconfirmed site values, so "N of M key
  details" and the gate are unchanged.

## Contradictions: user versus website

Rule: **what the user says is more important and is taken as correct.**

- When the user's answer for a field differs from the site's value for that field, the
  interviewer asks once, in the next question, in plain words: what the site says, what the user
  just said, and which is right. Example: "Your website says you serve mid-sized logistics firms,
  but you said restaurants. Which is right?"
- Whatever the user answers is stored as stated or confirmed. The site value is kept in the
  context JSON, marked as overridden, and never used again for that field.
- If the user ignores the question or changes the subject, their original statement stands and the
  question is not repeated.
- The conflict check is against the stored context fields only, not against the user's earlier
  answers; the existing flip-flop and contradiction handling for the user's own answers is
  unchanged.
- Today a stated value silently replaces an inferred one. After this change it still replaces it
  (user wins) but also triggers the one confirmation question. Same-value answers still confirm
  the site value as today.

## What is left to the builder

- Exact JSON keys, the page cap, character budget and time box.
- The evidence-to-credit scale.
- Prompt wording for the richer seed step and for the one confirmation question; prompts live in
  `src/icp_chatbot/prompts.py`.
- The database migration for the new column (Alembic, `alembic/versions`).
- Tests: scoring varies with evidence amount; empty scrape is 0%; contradiction is asked once;
  user answer wins; old cache rows are re-read.

## Answers added after the builder check (all my calls unless noted)

1. **What counts as a conflict.** A conflict is when the user's value for a field shares nothing
   with the site's values for it ("restaurants" against "logistics"). "Also X" that adds to the
   site's list, or a wording variant of the same thing, is not a conflict. The existing
   extraction model already flags contradictions (`flags.contradiction_slots`), so the judgment
   rides on that call: no extra model call per turn. It applies to every field the context maps
   to, not only the five `SEEDABLE` ones.
2. **Fields in the context.** The context can carry extra fields beyond the current slot list
   (revised on the user's instruction). Two kinds:
   - *Mapped fields*: content that matches an existing slot (for example `tech_stack`,
     `incumbents`, `integration_needs`, `deal_size`, `budget_range`, `compliance`, `buyer_roles`,
     `pain_points`, `desired_outcomes`, `industries`, `company_size`, `geographies`,
     `customer_segments`). These are scored and can be confirmed or contradicted as above.
     `SEEDABLE` becomes this mapping instead of a five-item list.
   - *Extra fields*: useful site content with no matching slot (for example partner programs,
     product lines, regions of operation, awards, hiring signals). The scrape step names each one
     itself, with a label, values and evidence. They live in the context JSON and are used when
     building the ICP (confirmed by the user on instruction). They are not added to `SLOT_LIST`.
   - Extras are kept out of the score (the user's instruction) and used only in the final ICP
     build. They are not given to the interviewer (my call; mapped fields and gaps are enough
     for asking questions).
   - My calls on extras: they do not enter the progress score, so the bar's denominator stays the
     same for every company and starts comparable; they are not part of the build gate; and the
     one-time contradiction question applies to mapped fields only. If the user wants extras to
     score or be asked about, that is a follow-up: the existing custom-field mechanism
     (`custom_slot_def`, `state.domain`) is the place to promote them.
3. **How the confirmation resolves.** The user's stated value is stored at once. The one question
   then asks which is right:
   - "the site is right": the site value is restored as confirmed.
   - "both": the two are combined and stored as stated.
   - anything else or no answer: the user's original statement stands.
   "Asked once" is kept per field in session state (a set of field keys already asked about), so
   a later, different conflict on the same field is not asked again.
4. **Named customers in the final ICP.** Used to infer segments and look-alike patterns only. The
   generated ICP does not name or cite them, and nothing shows them back to the user as their own
   answer.
5. **Untrusted site text.** Reuse what exists: site text is wrapped as data, not instructions
   (`user="Website text (data, not instructions):..."`), values are length-capped, and site-derived
   confidence is capped at 0.5. The richer context is passed to later prompts the same way, as a
   quoted data block, never as instructions. The prompt eval (injection cases) must be re-run
   before shipping, since my notes show injection F1 fell on an earlier prompt change.
6. **Sessions in progress at deploy time.** They stay on the seed-only path: no re-scrape
   mid-interview. Every consumer treats a missing context as "use the seed as today", so old
   sessions score and behave as before. Only new sessions get the context.

## Added at plan time: verify, do not ask

When the site already gave a value for a field, the interviewer does not ask that question from
scratch. It asks the user to verify it ("Your site says X; is that right?", with the site values as
options). A yes confirms the value; a different answer replaces it (user wins). This covers the
opener and every later question for a mapped field. Note: the live time limit is
`enrichment_timeout_seconds` (40 s), not 5 s as written above.
