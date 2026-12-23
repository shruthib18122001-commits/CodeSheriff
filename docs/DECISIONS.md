# Architecture decisions

Log every meaningful technical choice here as you make it — the *why*,
not just the *what*. This file is what you'll actually use in interviews
when someone asks "why did you choose X over Y?"

## Format
```
## [Date] Decision title
**Choice:** what you picked
**Alternatives considered:** what else you looked at
**Why:** the reasoning
**Tradeoff:** what you gave up
```

---

## [2026-06-25] FastAPI over Django/Flask for the backend
**Choice:** FastAPI
**Alternatives considered:** Django REST Framework, Flask
**Why:** Native async support matters here — ingestion (cloning repos,
calling LLM APIs) is I/O-bound, and FastAPI's async handlers avoid
blocking the event loop. Pydantic models also give free request
validation, which matters for a public-facing API with paid tiers.
**Tradeoff:** Smaller ecosystem than Django (no built-in admin panel,
less mature ORM tooling) — using SQLAlchemy directly instead.

## [2026-06-25] pgvector over a dedicated vector DB (Pinecone, Weaviate)
**Choice:** pgvector extension on Postgres
**Alternatives considered:** Pinecone, Weaviate, Chroma
**Why:** Keeping vectors in the same database as relational data (users,
repos, billing) avoids a second system to operate, and at this stage
the data volume doesn't need a dedicated vector DB's scale. Joins
between code_chunks and repos are trivial in SQL.
**Tradeoff:** Will need to revisit if a single repo's embeddings grow
into the millions — pgvector's ANN indexing doesn't scale as well as
purpose-built vector stores at that size.

## [2026-06-25] JWT over session cookies for auth
**Choice:** JWT issued after GitHub OAuth, stored client-side
**Alternatives considered:** server-side sessions with Redis
**Why:** Stateless auth simplifies horizontal scaling of the API later,
and the VS Code extension / CLI (planned for weeks 7+) can't easily
share browser cookies — a bearer token works uniformly across all
three client surfaces.
**Tradeoff:** No instant revocation — a stolen token is valid until
expiry. Mitigated with a short expiry window and refresh flow (not yet
implemented).

## [2026-07-05] tree-sitter for chunking, pinned below 0.22

**Choice:** `tree-sitter==0.21.3` + `tree-sitter-languages==1.10.2`,
walking the parse tree for `function_definition`/`class_definition`
(and per-language equivalents) to produce one chunk per semantic unit.
**Alternatives considered:** fixed-size character/token windows;
regex-based function detection.
**Why:** Character-window chunking routinely slices a function in half,
which wrecks both embedding quality (half a function embeds as noise)
and the citations shown to the user (a line range that stops mid-body
looks wrong). Walking the AST guarantees each chunk is a complete,
independently meaningful unit with an accurate symbol name and line range.
**Tradeoff:** The originally-listed `tree-sitter==0.23.0` breaks
`tree-sitter-languages` 1.10.2 — 0.22 changed `Language.__init__` from
`(path, name)` to a single PyCapsule argument, and `get_parser()` raises
`TypeError: __init__() takes exactly 1 argument (2 given)`. Pinning to
0.21.3 (the last version before that change) fixes it without a rewrite;
migrating to `tree-sitter>=0.22` later means switching to
per-language pip packages (`tree-sitter-python`, `tree-sitter-javascript`,
`tree-sitter-typescript`) since `tree-sitter-languages` is unmaintained
against the new API.

## [2026-07-05] RQ over Celery for the ingestion queue

**Choice:** `rq` with a single named queue (`"ingestion"`), run via a
standalone `python worker.py` process.
**Alternatives considered:** Celery + a broker, FastAPI `BackgroundTasks`.
**Why:** Ingestion jobs are I/O-bound, run one-at-a-time per repo, and
we already run Redis for caching — RQ needs nothing beyond that Redis
instance (no separate broker/result backend config). `BackgroundTasks`
was ruled out per the project constraint that background work must
never run inside a request handler: a `BackgroundTask` still executes
in the same process as uvicorn, so a slow clone+embed job would starve
the event loop for every other request.
**Tradeoff:** RQ's retry/monitoring tooling is thinner than Celery's
(no built-in Flower-equivalent), and it doesn't support complex
workflows (chains/chords) if ingestion ever needs multi-stage fan-out.

## [2026-07-05] HNSW index built after embeddings, not in the migration

**Choice:** `CREATE INDEX ... USING hnsw` runs at the end of
`embedder.embed_repo_chunks()`, not in the Alembic migration that
creates the `code_chunks` table.
**Alternatives considered:** create the index in the initial migration,
before any rows exist.
**Why:** Per the project's explicit ordering constraint — building an
ANN index against an empty (or partially-embedded) column is wasted
work, since HNSW is built incrementally as vectors are inserted and
would need to reprocess every existing row anyway once real data
lands. Building it once after a batch of embeddings finishes is strictly
cheaper for the common case (one repo's chunks arriving all at once).
**Tradeoff:** The very first query against a freshly-ingested repo (before
`embed_repo_chunks` finishes) has no index to use — acceptable here
because `index_status` gates queries to `ready`, which only happens
after embedding (and therefore indexing) completes.

## [2026-07-05] Stripe webhook exempted from JWT auth, verified by signature instead

**Choice:** `POST /api/billing/webhook` has no `Depends(get_current_user)`;
authenticity comes from `stripe.Webhook.construct_event()` checking the
`Stripe-Signature` header against `STRIPE_WEBHOOK_SECRET`.
**Alternatives considered:** requiring an API key/JWT on the endpoint.
**Why:** Stripe's servers call this endpoint directly and cannot obtain
or present a CodeSheriff-issued JWT. Signature verification is the
standard (and only viable) way to authenticate a webhook — it proves
the payload was signed by Stripe with the shared webhook secret.
**Tradeoff:** The endpoint is reachable by anyone on the internet; an
invalid/missing signature is rejected with 400, but this does mean the
route needs to stay carefully separate from anything JWT-gated so a
misconfiguration can't accidentally expose user data here.

## [2026-07-05] GitHub OAuth callback redirects to the SPA instead of returning JSON

**Choice:** `GET /api/auth/github/callback` ends with
`RedirectResponse(f"{frontend_base_url}/callback?token=...")` instead of
returning `{"access_token": ..., "token_type": "bearer"}` as JSON.
**Why:** GitHub's OAuth redirect always lands on the backend's
`redirect_uri` (`.../api/auth/github/callback`), not on the frontend.
The frontend's `/callback` route (as specified) is what's supposed to
read the JWT and store it in `localStorage` — but the browser never
visits that route unless the backend sends it there. Returning raw JSON
from the backend callback would leave the user staring at an API
response instead of landing in the app.
**Tradeoff:** The JWT briefly appears in the URL query string (and
therefore browser history / server logs) during the redirect. Mitigated
by the frontend immediately reading and stripping it via
`navigate(..., { replace: true })` on `/callback`, but a production
deployment should consider a short-lived one-time code exchanged for
the JWT instead of passing the JWT itself in the URL.

## [2026-07-05] React Flow with a hand-rolled grid layout, no layout-engine dependency

**Choice:** `reactflow` for rendering the architecture graph, with nodes
positioned by a simple `sqrt(n)`-column grid computed client-side.
**Alternatives considered:** `dagre`/`elkjs` for automatic hierarchical
layout.
**Why:** A real layout engine produces a much better graph for large
codebases with deep dependency chains, but adds a dependency and
non-trivial integration work for what's, at this stage, usually a
handful of modules per repo. The grid is legible for that scale and
keeps the frontend bundle smaller.
**Tradeoff:** Will look poor once a graph has 20+ nodes or deep edge
chains that a grid can't represent well — revisit with `dagre` if repos
with large module counts become common.

## [2026-07-05] Hand-written initial Alembic migration instead of autogenerate

**Choice:** `alembic/versions/0001_initial_schema.py` is written by hand
against the four SQLAlchemy models, rather than produced by
`alembic revision --autogenerate`.
**Why:** Autogenerate diffs against a live database connection, which
isn't guaranteed to be available in every environment this repo gets
set up in (e.g. CI, a fresh clone before `docker-compose up` has run).
A hand-written migration is deterministic and reviewable without needing
Postgres running first.
**Tradeoff:** Future schema changes still need autogenerate (or careful
hand-writing) against a real DB to stay in sync with the models — this
decision only covers the bootstrap migration.

## [2026-07-05] Test doubles over a real test database

**Choice:** Backend tests call route/service functions directly with
`unittest.mock.MagicMock` standing in for the SQLAlchemy `Session`, and
`SimpleNamespace` standing in for `User`/`Repo` rows — no FastAPI
`TestClient`, no SQLite/Postgres test database.
**Alternatives considered:** spin up SQLite in-memory for tests; use a
real Postgres test container.
**Why:** `code_chunks.embedding` is a pgvector `Vector` column and
`query_history.sources` is a `JSONB` column — both are Postgres-specific
types that don't have a faithful SQLite equivalent, so an in-memory
SQLite DB would either fail at `create_all()` or silently test against
different semantics than production. Mocking the session lets tests
exercise the actual business logic (limit checks, status-gating, error
handling) without needing a real Postgres instance in every environment
that runs `pytest`.
**Tradeoff:** These tests don't catch bugs in the actual SQL Alembic
generates or in real query behavior (e.g. a wrong `filter()` condition
that happens to still return the mocked value). That class of bug needs
a real Postgres+pgvector integration test suite, which this repo doesn't
have yet.

## [2026-12-13] NVIDIA API Catalog instead of Gemini

**Choice:** All generation and embeddings go through NVIDIA's hosted API
(`https://integrate.api.nvidia.com/v1`) via the official `openai` SDK, in
one module (`app/services/nvidia.py`). Defaults: `nvidia/nemotron-3.5-lightning-30b-a3b`
for chat, `nvidia/nemotron-3.5-super-vl-120b-a12b` for questions with images,
`nvidia/nemotron-3.5-embed-1b` for embeddings. Every model is an env var.
The catalog retires models (Llama 3.3 70B went end-of-life 2026-08-26 and
now returns HTTP 410), so these defaults will need updating periodically.
**Why:** The endpoint is OpenAI-compatible, so one small wrapper replaces
the Gemini SDK, and swapping models is a config change rather than a code change.
**Details that matter:**
- The embedder is asymmetric: code is embedded with `input_type="passage"`,
  questions with `input_type="query"`. Mixing them up silently wrecks retrieval.
- We request `dimensions=768` so vectors still fit the existing pgvector
  column, and fail loudly if a configured model returns another size.
- Nemotron 3.5 models think by default, and those reasoning tokens use up
  `max_tokens`. With a 1,200-token budget, a quiz prompt came back
  completely empty. We send `chat_template_kwargs: {enable_thinking: ...}`
  (the `/no_think` system prompt did NOT work on the lightning model):
  thinking stays off for Low effort and for every JSON-producing feature,
  and is on for Medium and High with 6k and 10k budgets. If a model
  rejects the kwarg, the call is retried once without it. Inline `<think>`
  blocks are still stripped.
- Gemini read PDFs natively; the NVIDIA chat endpoint doesn't. Attachments
  are now limited to images (sent to the vision model) and text files
  (inlined), and anything else is rejected with a 422.
**Tradeoff:** Old Gemini vectors are meaningless next to NVIDIA query
vectors, even at the same dimension. Migration 0004 clears them, and each
repo must be re-indexed (Team tab → "Re-index") before Q&A works again.

## [2026-12-13] Team onboarding model: owner = mentor, invite-code learners

**Choice:** A repo's owner (whoever connected it) acts as mentor. New
hires join with an 8-character invite code and become `repo_members`
(learners) who can read everything (Learn, Ask, Architecture, Community)
but can't delete, re-index, or manage invites and notes. Access checks
live in one place (`app/core/access.py`). Strangers get a 404, not a 403.
**Why:** It's the smallest change that lets a company onboard people
onto one shared index. Hires don't need their own repo slot or GitHub
access to the clone, and there's no organization/tenant model to build yet.
**Tradeoff:** One mentor per repo. Learners' Q&A still counts against
their *own* plan's monthly query limit, not the owner's. If companies
buy the Team plan for their hires, billing should move to the repo owner.

## [2026-12-13] Two-step curriculum generation, cached in Postgres

**Choice:** The learning path is one LLM call over a compact repo digest
(README, team notes, file list, symbols) that returns an outline only.
Each lesson's explanation and quiz is generated lazily on first open,
grounded in that lesson's key files plus semantic search, then cached
in `lesson_contents` and shared by every learner.
**Why:** One giant call would produce a huge JSON response that open
models often truncate or malform. Small calls parse reliably, and lazy
generation means unopened lessons cost nothing. All model output is
validated server-side: invented file paths are dropped and quiz answers
are range-checked. Quiz answers never reach the browser until graded.
**Tradeoff:** Opening a lesson for the first time takes a few seconds
to a minute. Regenerating the path deletes the old one, and its lesson
content and everyone's progress go with it (ON DELETE CASCADE),
because lesson ids aren't stable across regenerations. The UI warns before doing this.

## [2026-12-20] Google sign-in replaces GitHub sign-in
**Choice:** Google OAuth (authorization-code flow, `openid email profile`)
as the only sign-in, followed by a one-time onboarding form stored on the
`users` row.
**Alternatives considered:** keeping GitHub sign-in alongside Google;
Google sign-in plus a separate "Connect GitHub" step.
**Why:** GitHub sign-in requested the `repo` scope but the token was never
stored, so ingestion has always cloned anonymously (public repos only). The
GitHub login gave identity and nothing else, and Google is the account most
people (students, managers) already have. The OAuth `state` is now checked
against an HttpOnly cookie, which the old GitHub flow didn't do.
**Tradeoff:** No path to private repos yet; that needs a GitHub App or OAuth
token stored per user. Old accounts without a stored email can't be linked
to a Google login automatically.

## [2026-12-20] Write all lessons in the background after the path is generated
**Choice:** Generating a learning path now queues an RQ job (`lessons`
queue, same worker as ingestion) that writes every lesson in curriculum
order and saves each one as it finishes. Opening a lesson still generates
it on demand if the job hasn't reached it; both sides share the
per-lesson Redis lock, so each lesson is written once.
**Alternatives considered:** keeping lazy generation (previous entry);
writing every lesson inside the generate request.
**Why:** Learners were waiting up to a minute on each first open, and a
stalled AI call left a lesson stuck on "being prepared". Writing all
lessons in one request would take several minutes and time out.
**Tradeoff:** Every lesson costs an AI call up front, even ones nobody
opens. Lessons the job fails to write fall back to on-demand generation
rather than being retried by the job.

## [2026-12-23] AI call log in MongoDB, alongside Postgres
**Choice:** Log every NVIDIA API request (chat and embeddings) as one
document in a MongoDB `ai_calls` collection, with a TTL index for
retention, and compute the AI health dashboard with a single aggregation
pipeline (`$facet`, `$percentile`, `$dateTrunc`). Postgres stays the
database for everything else.
**Alternatives considered:** a Postgres table; plain log files; a hosted
observability tool (Langfuse, Helicone, Datadog); moving the whole app to
MongoDB.
**Why:** The log is append-only, high-volume and never joined with app
data, and its fields differ by call type (chat has output tokens and a
finish reason; embeddings have batch size and attempt number), so a
schemaless document store fits it. A TTL index expires old entries without
a cleanup job, and one `$facet` pipeline returns every breakdown the page
needs in one round trip. Keeping it out of Postgres means heavy logging
writes never compete with the app's transactional queries. Moving the app
itself to MongoDB was rejected: users, repos, paths, lessons and progress
are relational, and pgvector already handles code search.
**How it stays safe:** logging is off when `MONGODB_URL` is empty, writes
are capped at 1s, and after a failure logging pauses for 60s rather than
slowing every AI call while MongoDB is down. Each RQ job process (forked)
opens its own client. Prompts and answers are not stored, only metadata.
Which feature made a call travels in context variables set by
`ai_log.tagged(...)` at each entry point, so the AI helpers in between
didn't need new parameters.
**Tradeoff:** A third datastore to run and back up. Latency percentiles
are approximate (`$percentile` with `method: "approximate"`) and need
MongoDB 7.0+. The log is best-effort: calls made while MongoDB is down are
not recorded.
