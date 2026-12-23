# CodeSheriff

AI-powered onboarding for engineering teams. Connect your team's GitHub repo
and CodeSheriff turns it into a hands-on training program for new hires: a
learning path generated from the real code, lessons with quizzes and exercises,
an AI mentor that answers questions with file/line citations, and a dashboard
for the mentor to track every new hire's progress.

## How a team uses it

1. **Mentor connects the repo** ("+ Connect"). CodeSheriff clones, parses and
   embeds it.
2. **Mentor adds team notes** (Team tab): setup steps, conventions, review
   process, who owns what. These are shown to hires and fed into every AI answer
   and lesson.
3. **Mentor generates the learning path** (Learn tab) and **creates an invite
   code** (Team tab).
4. **New hires sign in with Google, click "Join", and enter the code.** They
   work through the lessons, do the exercises, take the quizzes, and ask the AI
   mentor anything along the way.
5. **Mentor tracks progress** on the Team tab: lessons completed, quiz scores,
   where hires struggle, and the questions they're asking (often a sign of
   missing docs).

## Features

- **Learning path** — modules and lessons ordered from fundamentals to core
  flows to cross-cutting topics, generated from the indexed code. Each lesson
  lists the real files to read (linked to GitHub), explains how that part of
  the system works, and ends with a hands-on exercise and a quiz.
- **Quizzes & progress** — quizzes are grounded in your codebase and graded
  server-side. Passing (≥70%) completes the lesson; best scores are kept.
- **Team / mentor dashboard** — invite codes, team onboarding notes, per-hire
  progress, "where hires struggle" (lowest-scoring lessons), recent questions,
  and re-indexing from the latest commit.
- **Ask (codebase Q&A)** — grounded, cited answers (Markdown, clickable GitHub
  links) with follow-up context, starter questions for newcomers, adjustable
  effort (Low / Medium / High), and image or text-file attachments
  (screenshots, logs, configs).
- **Architecture map** — an interactive dependency graph of a repo's modules.
- **Drift detection** — flags where the README claims something the code no
  longer reflects.
- **Community** — a discussion thread per GitHub repo, shared by everyone
  learning it.
- **Billing** — Free / Pro / Team plans (Stripe), gating connected-repo count
  and monthly query volume. Joining a repo as a learner doesn't use a repo slot.
- **AI health** (admins) — every request to the AI provider is logged in
  MongoDB; a dashboard shows request volume, failure rate and why calls
  failed, reply time (typical and slowest 5%), and tokens, per feature and
  per model. See [AI call log](#ai-call-log-mongodb).

## Architecture

- **Frontend**: React + TypeScript (Vite)
- **Backend**: FastAPI
- **Database**: PostgreSQL + pgvector (semantic code search)
- **Cache / queue**: Redis + RQ (background ingestion worker)
- **AI call log**: MongoDB (one document per AI request; stats via aggregation)
- **AI**: tree-sitter (Python/JS/TS/TSX) for parsing; NVIDIA API Catalog
  (OpenAI-compatible) for embeddings (`nvidia/nemotron-3.5-embed-1b`) and
  generation (`nvidia/nemotron-3.5-lightning-30b-a3b`, plus
  `nvidia/nemotron-3.5-super-vl-120b-a12b` for images)
- **Billing**: Stripe (free / pro / team plans)

See `docs/DECISIONS.md` for architecture decision log (start this today —
write down *why* you chose each piece as you build it, not after).

## Local setup

### 1. Start Postgres + Redis + MongoDB
```bash
docker-compose up -d
```
Postgres is exposed on host port `5433` (not `5432`) to avoid clashing with a
locally installed Postgres. MongoDB (port `27017`) only holds the AI call log;
the app runs without it if `MONGODB_URL` is left empty.

### 2. Backend
```bash
cd backend
python3 -m venv venv
source venv/bin/activate          # on Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env              # then fill in Google OAuth + NVIDIA_API_KEY
alembic upgrade head
uvicorn app.main:app --reload
```
API runs at http://localhost:8000 — interactive docs at http://localhost:8000/docs

### 3. Ingestion worker
Repos stay stuck on `pending` without this running — it's what actually
clones, parses, and embeds a connected repo.
```bash
cd backend                        # same venv as above
python worker.py
```
**macOS note**: RQ forks a subprocess per job, which can crash immediately
with an Objective-C fork-safety `SIGABRT` on macOS. If the worker dies right
after picking up a job, run it with:
```bash
OBJC_DISABLE_INITIALIZE_FORK_SAFETY=YES python worker.py
```

### 4. Frontend
```bash
cd frontend
npm install
npm run dev
```
App runs at http://localhost:5173

## Google sign-in setup (needed before login works)

1. In Google Cloud Console, open **APIs & Services → OAuth consent screen**.
   Choose **External**, fill in the app name and your email, and add
   yourself under **Test users** (while the app is in "Testing", only test
   users can sign in).
2. Go to **APIs & Services → Credentials → Create credentials → OAuth client
   ID**, application type **Web application**.
3. Under **Authorized redirect URIs**, add
   `http://localhost:8000/api/auth/google/callback` (in production:
   `https://<your host>/api/auth/google/callback`).
4. Copy the Client ID and Client Secret into `backend/.env` as
   `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET`.

### First sign-in onboarding

The first time someone signs in they land on `/welcome`, a short form asking
their name, role, experience level, languages, goal, and team name and size.
Answers are stored on their `users` row (`PUT /api/me/profile`), and every
other page redirects to `/welcome` until it's filled in. `GET /api/me`
returns the signed-in user and `profile_completed`.

### Upgrading from GitHub sign-in

Run `alembic upgrade head` (migration `0005`). Accounts created with GitHub
sign-in are kept: signing in with a Google account whose verified email
matches the account's stored email links the two. Accounts without a stored
email (a private GitHub email) can't be linked automatically, and signing in
with Google creates a new account.

## AI call log (MongoDB)

Every request to the NVIDIA API (chat replies and embeddings) is written to
the `ai_calls` collection by `backend/app/services/ai_log.py`. Each document
records which feature made the call (Q&A chat, lesson, indexing, ...), the
repo and user, the model, latency, tokens in and out, whether the reply was cut
off by the token limit, and for failures a category (timed out, rate limited,
model unavailable, ...) plus the provider's error message. **Prompts and
answers are not stored.** Entries delete themselves after
`AI_LOG_RETENTION_DAYS` (a TTL index).

The **AI health** page (sidebar → AI health, at `/ai-health`) reads it through
`GET /api/ai-stats?days=1|7|30`, which runs one aggregation (`$facet` +
`$percentile` + `$dateTrunc`) in `backend/app/services/ai_stats.py`.

Setup, in `backend/.env`:
```
MONGODB_URL=mongodb://localhost:27017
ADMIN_EMAILS=you@gmail.com        # who can open the AI health page
```
Then restart the API and the worker. Needs MongoDB 7.0+ (for `$percentile`);
compose uses 8.2, because 8.0.x refuses to start on Docker Desktop's current
Linux kernel. For production you can point `MONGODB_URL` at a free MongoDB
Atlas cluster instead of the bundled container.

Logging never breaks an AI call: each write is capped at 1 second, and if
MongoDB is unreachable logging pauses for 60 seconds instead of retrying on
every call. To run the stats test against a real MongoDB:
```bash
MONGODB_TEST_URL=mongodb://localhost:27017 pytest tests/test_ai_stats.py
```

## NVIDIA API setup

1. Create a free key at https://build.nvidia.com (it starts with `nvapi-`) and
   set `NVIDIA_API_KEY` in `backend/.env`.
2. Models are configurable in `.env`: `NVIDIA_CHAT_MODEL`,
   `NVIDIA_VISION_MODEL` (used only for image attachments),
   `NVIDIA_EMBEDDING_MODEL`, and an optional `NVIDIA_REASONING_MODEL` used
   only for "High" effort questions. Any model on the catalog works if it
   supports chat completions; the embedding model must accept the
   `dimensions` parameter (vectors are stored at 768 dims). NVIDIA retires
   catalog models over time. If calls start failing with **HTTP 410 Gone**,
   list the live models with
   `curl -H "Authorization: Bearer $NVIDIA_API_KEY" https://integrate.api.nvidia.com/v1/models`
   and update these settings.
3. `DEFAULT_EFFORT` (`low` / `medium` / `high`) is the effort used when a request
   doesn't pick one. Low turns the model's thinking off (fast). Medium and High
   turn it on with a larger token budget, so they're slower but more thorough.
4. The free tier is rate-limited per minute. Ingesting a large repo retries
   on 429s automatically, but it can take a while.

### Upgrading from the Gemini version

Run `alembic upgrade head`. Migration `0003` adds the onboarding tables, and
`0004` clears the old Gemini embeddings: they're in a different vector
space, so they'd return wrong matches. Then open each repo's **Team** tab
and click **Re-index from latest commit**. You can delete `GEMINI_API_KEY`
from `.env`. It's ignored if left in.
