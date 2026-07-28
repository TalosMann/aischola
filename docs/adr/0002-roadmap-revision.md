# ADR 0002 — Roadmap revision from product-vision clarification

**Status:** Accepted (2026-07-27, user decision)
**Context:** The user clarified the product vision, which diverges from
SCHOLA_AI_SPEC.md §10's phase plan. This ADR records the deltas; the spec file
stays as the origin document, this ADR is the authority where they conflict.

## Decisions

1. **Global baseline = base LLM (no corpus).** Not a curated global corpus. The
   router's fallback tier is the `no_rag` strategy, answer always flagged
   out_of_scope. (Implemented Phase 4; see BUILD_NOTES.)

2. **Cut spec Phase 5 (student corpus submission/approval).** The teacher owns
   and submits the corpus; students consume and are assessed, they do not
   contribute documents. The `corpus_submissions` table (§7) and the
   submit→approve→re-index workflow are dropped from v1. (The table can stay
   unused in the schema or be removed in a later migration — left in place for
   now; no endpoints target it.)

3. **New subsystem: Assessment (testing & grading).** Not in the spec. Teacher-
   authored tests + auto-grading + results routed back to the teacher AND fed
   into the student profile's interaction_history (closing the learn→test→adapt
   loop). Needs new tables (tests, test_questions, test_attempts/results) and
   endpoints — added as its own phase after pedagogy + delivery exist (grading
   depends on lesson/quiz content).

4. **Revised phase order** (replaces §10 from Phase 5 onward):
   - Phase 6 — Pedagogy/disability layer (adapt to student profile).
   - Phase 7 — Delivery modes + content synthesis (text / quiz / game / visual).
   - Phase A — Chat interface (multi-turn student learning over the query engine).
   - Phase B — Assessment (teacher tests, auto-grade, results → teacher + profile).
   - Phase 8 — Frontend (teacher UI + student UI wiring it together).

## Modularity requirement (cross-cutting)

The product will evolve on consumer feedback, so every axis must stay
swappable behind a stable contract — the §3 plugin pattern applies to all of:
- RAG strategies (done), delivery modes / games / modalities, pedagogy
  strategies: ABC + registry + factory + conformance suite; add one = one file
  + one registry line.
- Teacher UI and student UI: kept as separate routers/templates/bundles so
  either can be replaced without touching the other or the Python core.
- Assessment graders: pluggable too (auto-grade rule/LLM strategies) so grading
  logic can change without touching test authoring or the profile loop.
