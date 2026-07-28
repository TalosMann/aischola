# ADR 0001 — Background job mechanism for corpus ingestion

**Status:** Accepted (Phase 3)
**Context:** §5 / §13 leave the task-queue technology OPEN — "Celery or RQ with
Redis, or FastAPI `BackgroundTasks` if v1's ingestion volume is low enough."

## Decision

Use **FastAPI `BackgroundTasks`** for v1. No Redis, no Celery/RQ.

## Rationale

- v1 is self-hosted, single-institution (§2/§5). Ingestion is teacher-initiated
  and infrequent — a teacher uploading a corpus a handful of times, not a
  high-throughput queue. This is squarely the "volume is low enough" case §5
  names.
- Keeps the deployment to two containers (app + Postgres); adding Redis + a
  worker process is real operational weight that the v1 load does not justify.
- The upload endpoint returns immediately (`202 indexing`); the HTTP request is
  never blocked on chunk/embed/extract (the §5 requirement).

## Consequences / boundaries

- Ingestion runs in the app process. A process restart mid-ingest leaves the
  corpus in `indexing`; the status column makes that visible and re-uploadable.
  A future requeue-on-boot sweep can reconcile stuck rows if needed.
- No cross-process retries or concurrency limits. Acceptable at v1 volume.
- **Migration path (documented, not built):** the ingestion entry point is a
  single function `ingestion.service.run_ingestion(...)`. Moving to RQ/Celery
  later means enqueuing that function instead of scheduling it as a
  BackgroundTask — the corpus-status state machine and the strategy.index()
  call do not change. Revisit when: multi-institution SaaS, large corpora
  (minutes-to-hours per ingest), or a need for horizontal worker scaling.
