"""
Real-time TEXT analysis route (browser extension backend).

POST /api/analyze-text
    body: { "text": "<raw page / selection text>", "url": "<optional source url>" }
    returns: clauses (with 4-way category), important phrases with CHARACTER
             offsets, per-category counts, and one-line summaries.

This powers the browser plug-in: the content script scrapes the Terms &
Conditions text from the live page and sends it here; the response is used to
highlight risky/important/compulsory clauses inline in real time.
"""
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services import pipeline_service as svc

logger = logging.getLogger("analyzer.analyze_text")

router = APIRouter(prefix="/api", tags=["analyze-text"])

# generous cap so we don't choke on a whole page, but still bounded
_MAX_CHARS = 200_000


class AnalyzeTextRequest(BaseModel):
    text: str
    url: str | None = None


@router.post("/analyze-text")
def analyze_text(req: AnalyzeTextRequest):
    """Analyze raw text (from a web page) and return highlights + summaries."""
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="No text provided.")
    if len(text) > _MAX_CHARS:
        text = text[:_MAX_CHARS]

    try:
        pipeline = svc.get_text_pipeline()
        result = pipeline.analyze_text(text)
    except Exception as e:
        logger.exception("analyze-text failed")
        raise HTTPException(status_code=500, detail=f"Analysis failed: {e}")

    result["source_url"] = req.url
    return result
