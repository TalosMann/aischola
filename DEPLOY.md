# Deploying the friends/beta test launch

A minimal path to get Schola AI reachable by a WeChat group of friends, on a
cheap Hong Kong/Singapore VPS, with real HTTPS and basic cost/abuse guardrails
on. This is the "move fast" software-side launch — it does not touch anything
about disability accommodations or pedagogical content, which stay gated on
real teacher review regardless of how the infra ships.

## 1. Get a VPS + a domain

- Any Hong Kong or Singapore VPS with 2GB+ RAM (e.g. Vultr, DigitalOcean,
  Alibaba Cloud Lite, Tencent Cloud Lite) — HK/SG keeps latency low for
  mainland friends without needing a mainland ICP license.
- A cheap domain (or a subdomain of one you already own) pointed at the VPS's
  IP via an **A record**. Caddy (below) needs a real domain to get a free
  Let's Encrypt certificate — it cannot issue one for a bare IP address.
- Open inbound ports 80 and 443 in the VPS's firewall/security group. Nothing
  else needs to be open to the internet.

## 2. Install Docker on the VPS

```bash
curl -fsSL https://get.docker.com | sh
```

(Docker Compose v2 ships as the `docker compose` plugin with that script —
no separate install needed.)

## 3. Ship the code

```bash
git clone <your repo url> schola-ai
cd schola-ai
```

## 4. Configure secrets

```bash
cp .env.prod.example .env.prod
```

Edit `.env.prod` and fill in:
- `JWT_SECRET` — generate with `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`
- `DEEPSEEK_API_KEY` / `SILICONFLOW_API_KEY` / `ZHIPU_API_KEY` — whichever
  provider(s) you're using (China-based providers — no PIPL cross-border
  transfer question to resolve before a China-based pilot)
- `DOMAIN` — the domain from step 1

**Before going further, set a real cost cap.** In `config.yaml`, under
`limits:`, set `budget_usd` to a real number (e.g. `20`) — it defaults to `0`
(disabled), the one limit here that is NOT already safe-by-default.
`llm_requests_per_window` is already a sane `20` per user per 5 minutes; raise
it only if friends report being throttled.

## 5. Bring the stack up

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.prod up -d --build
```

This runs `db` (internal-only, not published), `app` (internal-only, Caddy
reaches it at `app:8000`), and `caddy` (the only internet-facing service —
auto-HTTPS via Let's Encrypt using `DOMAIN`). Check it came up clean:

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f caddy
```

Caddy should log a successful certificate issuance for your domain within
about a minute (assuming the A record has already propagated).

## 6. Bootstrap the first institution/admin

Visit `https://<your-domain>/web/login` in a browser. Since no institution
exists yet, the page shows a "First-run setup" card instead of a join form —
fill in an institution name ("Beta" works fine) and your own admin
email/password, submit, and you're logged in as that institution's admin.
(`/admin/bootstrap`/`/web/bootstrap` permanently 409s the moment any
institution exists, so this only works once, by design.)

## 7. Mint an access code for your friends

From the teacher/admin dashboard (`/web/teacher`), click **Mint code**. That
calls the existing self-service `AccessCode` → `/auth/join` flow — no new code
needed, just reused exactly as it already works for real institutions. By
default it mints one code good for a single join; for a WeChat group link
good for the whole group at once, mint via the API instead with a higher
`uses_remaining`:

```bash
curl -X POST https://<your-domain>/admin/access-codes \
  -H "Authorization: Bearer <admin token>" \
  -H 'Content-Type: application/json' \
  -d '{"role": "student", "uses_remaining": 30}'
```

Share `https://<your-domain>/web/login` plus the code in the group. Once the
instance is bootstrapped, that same login page shows a "Join with an access
code" form — friends fill in the code plus their own email/password and
they're in.

## 8. Teacher accounts + content

Your own content/pedagogy review process (the part staying on the "get it
perfect" track, not "move fast") happens exactly as it does in dev — log in as
the Beta admin, `POST /admin/teachers` for yourself or whoever is curating
content, then upload corpora through the existing teacher flow. Nothing about
that changes for this launch.

## 9. Collecting structured feedback

A floating feedback widget (💬, bottom-right) is live on every page for
logged-in users — rating + free-text, tagged with the page and timestamp.
Three endpoints manage it (`api/feedback.py`), all institution-scoped so a
later second cohort's data never mixes with this one:

- `GET /admin/feedback` — every submission for your institution, newest first.
- `GET /admin/feedback/export` — the same as CSV, for pasting into a sheet.
- `GET /admin/impact` — one call that returns student count, session
  completion rate, per-level mastery distribution, feedback count/average
  rating, and running LLM cost (`core.usage.METER`) — the shape of numbers a
  funding conversation actually wants, assembled from data that already
  exists elsewhere rather than tracked specially for this.

Pull `/admin/impact` and `/admin/feedback/export` periodically (or right
before talking to X3co) rather than building a dashboard for v1 — it's a
teacher/admin-only JSON/CSV endpoint, curl or a spreadsheet import is enough
at this scale.

## 10. Day-to-day operations

- **Logs**: `docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f app`
- **Restart after a code change**:
  `docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.prod up -d --build app`
  (db and caddy are untouched by an app-only rebuild)
- **New migrations**: `docker compose -f docker-compose.yml -f docker-compose.prod.yml exec app alembic upgrade head`
- **Backups**: the Postgres data lives in the `pgdata` named volume. At this
  scale, a cron'd `docker compose exec db pg_dump -U schola schola > backup.sql`
  to somewhere off the VPS is enough — no need for anything fancier for a
  friends-sized pilot.

## What this deliberately does not cover

- IRB/ethics approval — only relevant if outcome data (e.g. the RAG-strategy
  experiment's randomized arms) ends up feeding an institutional or published
  claim rather than your own product iteration. Not an engineering question.
- Scaling past a few dozen concurrent friends — the app runs a single uvicorn
  worker by design for now; revisit `--workers` and connection pooling before
  a cohort larger than a pilot.
