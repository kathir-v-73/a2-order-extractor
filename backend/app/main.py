"""FastAPI application entrypoint."""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.app.db import check_db_health, init_db, session_scope
from backend.app.routers import bills, catalogue_orders, jobs
from backend.app.seed import seed_all
from extraction_core.gemini_client import GeminiClient


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db(create_tables_for_sqlite=True)
    with session_scope() as session:
        seed_all(session)
    threading.Thread(target=GeminiClient().verify_models_at_startup, daemon=True).start()
    yield


app = FastAPI(
    title="A² Order Extractor API",
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(jobs.router)
app.include_router(catalogue_orders.router)
app.include_router(bills.router)


@app.get("/health")
def health_check():
    db_ok = check_db_health()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "disconnected",
    }
