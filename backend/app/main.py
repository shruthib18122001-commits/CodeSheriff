from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import sqlalchemy

from app.api import ai_stats, auth, me, repos, query, billing, community, onboarding as onboarding_api
from app.core.config import settings
from app.db.session import engine, Base
from app.models import user, repo, code_chunk, query_history, community_post, onboarding


@asynccontextmanager
async def lifespan(app: FastAPI):
    with engine.connect() as conn:
        conn.execute(sqlalchemy.text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.commit()
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="CodeSheriff API",
    description="AI-powered codebase onboarding and intelligence platform",
    version="0.1.0",
    lifespan=lifespan,
)

# Allow the React dev server (local) and the deployed frontend origin
# (FRONTEND_BASE_URL) to talk to this API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted({"http://localhost:5173", settings.frontend_base_url.rstrip("/")}),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/api/auth", tags=["auth"])
app.include_router(me.router, prefix="/api/me", tags=["me"])
app.include_router(repos.router, prefix="/api/repos", tags=["repos"])
app.include_router(query.router, prefix="/api/query", tags=["query"])
app.include_router(billing.router, prefix="/api/billing", tags=["billing"])
app.include_router(community.router, prefix="/api/community", tags=["community"])
app.include_router(onboarding_api.router, prefix="/api/onboarding", tags=["onboarding"])
app.include_router(ai_stats.router, prefix="/api/ai-stats", tags=["ai-stats"])


@app.get("/health")
def health_check():
    return {"status": "ok"}
