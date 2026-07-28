# ADR 0003 — Content-synthesis cache

**Status:** Accepted (Phase 7)
**Context:** §13 leaves the Content Synthesis cache store OPEN (Postgres vs
Redis). §10 Phase 7 keys it per (query_hash, student_id, rag_strategy).

## Decisions

1. **In-memory cache for v1.** A dict on the `ContentSynthesizer` (held in app
   state). No Redis, no cache table — consistent with ADR 0001 (BackgroundTasks,
   no Redis) and v1's single-institution, low-volume profile.

2. **Key = (query_hash, rag_strategy)** — NOT student_id. Synthesis (LLM script
   + Q&A from the grounded answer) is student-agnostic; per-student adaptation
   is the downstream pedagogy step, which is deterministic and cheap, so it does
   not need caching. This deviates from §10's proposed key (which included
   student_id) — dropping student_id makes the cache shared across students
   asking the same thing, which is the correct granularity for the expensive
   (LLM) step. The produced `lessons` rows are still per-student (they record
   the adapted content + mode + pedagogy).

## Consequences / migration

- Cache is lost on restart (acceptable at v1 volume; a cold lesson just
  re-synthesizes). Not shared across processes — fine for the single app
  process (ADR 0001).
- Migration path: swap the dict for a Postgres-backed store (reuse
  `shared.llm_cache` or a `lesson_synthesis_cache` table) or Redis when volume
  or multi-process serving demands it. The `ContentSynthesizer.synthesize(...,
  cache_key=...)` seam does not change — only the backing store behind it.
