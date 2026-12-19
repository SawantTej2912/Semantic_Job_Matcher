
import sys
import os
import logging

# Add project root to Python path for services imports
# This is needed for Docker container to find the services/ directory
project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '../..'))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

logging.basicConfig(
    level=os.getenv('LOG_LEVEL', 'INFO').upper(),
    format='%(asctime)s %(levelname)s %(name)s: %(message)s',
)

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.api import routes
from app.routes import search, resume, evaluation, ops, feedback
from app.middleware import RequestTraceMiddleware

app = FastAPI(
    title=settings.PROJECT_NAME,
    description="Real-Time Job Recommendation & Resume Intelligence System",
    version="1.0.0"
)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Configure appropriately for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Request id + trace row for POST /api/resume/* and /api/search/* (added after CORS so it wraps the app)
app.add_middleware(RequestTraceMiddleware)

# Include routers
app.include_router(routes.router, prefix="/api/v1")
app.include_router(search.router)  # Search endpoints at /api/search
app.include_router(resume.router)  # Resume endpoints at /api/resume
app.include_router(evaluation.router)  # Offline retrieval metrics at /api/evaluation
app.include_router(ops.router)  # Request/LLM ops summary at /api/ops
app.include_router(feedback.router)  # Match feedback + review at /api/feedback

@app.on_event("startup")
def run_migrations():
    from services.db.migrate import apply_migrations, wait_for_postgres
    wait_for_postgres()
    apply_migrations()
    # Load the embedding model now so the first search doesn't pay the cold start.
    from services.embeddings.provider import get_provider
    get_provider()
    from services.retrieval import pipeline
    if pipeline.config_from_env().rerank == 'ce':  # opt-in (experiment 5 rejected it): load the cross-encoder only when enabled
        from services.retrieval.rerank import get_reranker
        get_reranker()


@app.get("/health")
def health():
    """Liveness + readiness: DB ping and whether any provider is configured for the skill-gap task (booleans only)."""
    from fastapi.responses import JSONResponse
    from services import llm
    db_ok = True
    try:
        from services.db.postgres import get_connection
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        finally:
            conn.close()
    except Exception:
        db_ok = False
    body = {"status": "ok" if db_ok else "degraded", "db": db_ok,
            "llm_skill_gap_configured": bool(llm.is_available("skill_gap"))}
    return JSONResponse(body, status_code=200 if db_ok else 503)


@app.get("/")
async def health_check():
    """
    Health check endpoint.
    """
    return {"status": "ok", "service": settings.PROJECT_NAME}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.HOST, port=settings.PORT)
