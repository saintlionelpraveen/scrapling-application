"""
main.py — FastAPI entry point for the Grant Scraper web application.

Endpoints:
  POST /api/scrape   — Kick off a scrape job
  GET  /api/grants   — Retrieve all stored grants (auto-cleans expired)
  DELETE /api/grants/{id} — Delete a single grant
  DELETE /api/grants  — Clear all grants
  GET  /api/history   — Retrieve scrape history with AI usage
  GET  /api/history/stats — Aggregate stats
  DELETE /api/history/{id} — Delete a single history record
  DELETE /api/history  — Clear all history
  GET  /              — Serve the frontend
  GET  /history       — Serve the history page
"""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from database import (
    init_db, upsert_grant, get_all_grants, delete_grant, clear_all_grants,
    insert_scrape_history, get_scrape_history, delete_scrape_history,
    clear_scrape_history, get_history_stats,
)
from scraper import scrape_grants, discover_page_count

# ── Logging ──────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(levelname)-7s │ %(name)s │ %(message)s",
)
logger = logging.getLogger("grant_app")

# ── App Lifespan ─────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize DB on startup."""
    logger.info("Initializing database…")
    init_db()
    logger.info("Grant Scraper ready ✓")
    yield
    logger.info("Shutting down…")

app = FastAPI(
    title="Grant Scraper",
    description="Scrape grant details from any website using Scrapling + smart pattern matching",
    version="2.0.0",
    lifespan=lifespan,
)

# ── Static Files ─────────────────────────────────────────────
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ── Pydantic Models ──────────────────────────────────────────
class ScrapeRequest(BaseModel):
    url: str = Field(..., description="Target website URL to scrape", min_length=5)
    page_limit: int = Field(1, description="Max pages to scrape (0 = all)", ge=0, le=500)
    ai_model: str = Field("auto", description="Extraction engine (auto, none, groq, gemini)")
    api_key: str = Field("", description="API Key for AI model if selected")


class ScrapeResponse(BaseModel):
    success: bool
    grants_saved: int
    metadata: dict


class GrantsResponse(BaseModel):
    success: bool
    count: int
    grants: list[dict]


class DiscoverRequest(BaseModel):
    url: str = Field(..., description="Target website URL to discover pages for", min_length=5)


# ── API Routes ────────────────────────────────────────────────
@app.post("/api/discover")
async def api_discover(req: DiscoverRequest):
    """Discover how many scrapable pages exist at a given URL."""
    logger.info("Discover request: url=%s", req.url)
    import asyncio
    try:
        result = await asyncio.to_thread(discover_page_count, req.url)
        return {
            "success": True,
            "pagination_pages": result["pagination_pages"],
            "content_pages": result["content_pages"],
            "url": req.url,
        }
    except Exception as e:
        logger.error("Discovery failed for %s: %s", req.url, e)
        return {
            "success": False,
            "pagination_pages": 1,
            "content_pages": 0,
            "url": req.url,
        }


@app.post("/api/scrape", response_model=ScrapeResponse)
async def api_scrape(req: ScrapeRequest):
    """Scrape a website for grant details using CSS selectors + regex (no LLM)."""
    logger.info("Scrape request: url=%s pages=%d", req.url, req.page_limit)

    try:
        result = await scrape_grants(
            url=req.url,
            page_limit=req.page_limit,
            llm_provider=req.ai_model,
            api_key=req.api_key,
        )
    except Exception as e:
        logger.exception("Scrape pipeline failed")
        raise HTTPException(500, detail=f"Scrape failed: {str(e)}")

    # Persist each extracted grant
    saved = 0
    for grant in result["grants"]:
        try:
            upsert_grant(grant, source_url=req.url)
            saved += 1
        except Exception as e:
            logger.error("Failed to save grant: %s — %s", grant, e)

    # Save scrape history
    try:
        insert_scrape_history(source_url=req.url, metadata=result["metadata"])
    except Exception as e:
        logger.error("Failed to save scrape history: %s", e)

    return ScrapeResponse(
        success=True,
        grants_saved=saved,
        metadata=result["metadata"],
    )


@app.get("/api/grants", response_model=GrantsResponse)
async def api_get_grants():
    """Retrieve all grants (expired ones are auto-cleaned)."""
    grants = get_all_grants()
    return GrantsResponse(success=True, count=len(grants), grants=grants)


@app.delete("/api/grants/{grant_id}")
async def api_delete_grant(grant_id: int):
    """Delete a single grant by ID."""
    if delete_grant(grant_id):
        return {"success": True, "message": f"Grant {grant_id} deleted."}
    raise HTTPException(404, detail="Grant not found.")


@app.delete("/api/grants")
async def api_clear_grants():
    """Delete all grants."""
    count = clear_all_grants()
    return {"success": True, "deleted": count}


# ── History API Routes ───────────────────────────────────────
@app.get("/api/history")
async def api_get_history():
    """Retrieve full scrape history with AI usage."""
    records = get_scrape_history()
    stats = get_history_stats()
    return {"success": True, "records": records, "stats": stats}


@app.get("/api/history/stats")
async def api_get_history_stats():
    """Aggregate stats across all scrape history."""
    stats = get_history_stats()
    return {"success": True, "stats": stats}


@app.delete("/api/history/{record_id}")
async def api_delete_history(record_id: int):
    """Delete a single scrape history record."""
    if delete_scrape_history(record_id):
        return {"success": True, "message": f"History record {record_id} deleted."}
    raise HTTPException(404, detail="History record not found.")


@app.delete("/api/history")
async def api_clear_history():
    """Delete all scrape history."""
    count = clear_scrape_history()
    return {"success": True, "deleted": count}


# ── Serve Frontend ────────────────────────────────────────────
@app.get("/")
async def serve_frontend():
    """Serve the main HTML page."""
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/history")
async def serve_history():
    """Serve the history page."""
    return FileResponse(os.path.join(STATIC_DIR, "history.html"))


# ── Run ───────────────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
