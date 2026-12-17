"""
Analysis progress tracker — SQLite-backed (Render-safe)
========================================================
Previously used an in-memory dict, which broke on Render because progress
written in the background worker thread was invisible to the polling request
when Render routes it to a different process.

Now reads/writes the `analysis_progress` table so every process sees the
same state.

Stages mirror the frontend ProgressSteps:
    0  queued / uploaded
    1  extracting text
    2  detecting clauses
    3  finding important phrases
    4  mapping highlights
    5  generating summaries
    6  complete
   -1  error
"""
from __future__ import annotations

import logging
from typing import Dict, Optional

logger = logging.getLogger("analyzer.progress_store")

STAGE_LABELS = {
    0: "Queued",
    1: "Extracting text",
    2: "Detecting clauses",
    3: "Finding important phrases",
    4: "Mapping highlights",
    5: "Generating summaries",
    6: "Analysis complete",
    -1: "Error",
}


def set_stage(document_id: str, stage: int, message: str = "") -> None:
    """Upsert the progress row for document_id in the DB."""
    try:
        from app.models.database import SessionLocal
        from app.models.db_models import AnalysisProgress
        import datetime

        with SessionLocal() as db:
            row = db.query(AnalysisProgress).filter_by(
                document_id=document_id
            ).first()
            now = datetime.datetime.now(datetime.timezone.utc)
            if row is None:
                row = AnalysisProgress(document_id=document_id)
                db.add(row)
            row.stage = stage
            row.label = STAGE_LABELS.get(stage, "")
            row.message = message
            row.done = int(stage == 6)
            row.error = int(stage == -1)
            row.updated_at = now
            db.commit()
    except Exception as e:
        logger.warning("progress_store.set_stage failed for %s: %s", document_id, e)


def get_progress(document_id: str) -> Optional[Dict]:
    """Return the latest progress dict for document_id, or None."""
    try:
        from app.models.database import SessionLocal
        from app.models.db_models import AnalysisProgress

        with SessionLocal() as db:
            row = db.query(AnalysisProgress).filter_by(
                document_id=document_id
            ).first()
            if row is None:
                return None
            return {
                "document_id": row.document_id,
                "stage": row.stage,
                "label": row.label,
                "message": row.message,
                "done": bool(row.done),
                "error": bool(row.error),
            }
    except Exception as e:
        logger.warning("progress_store.get_progress failed for %s: %s", document_id, e)
        return None


def clear(document_id: str) -> None:
    """Remove the progress row for document_id."""
    try:
        from app.models.database import SessionLocal
        from app.models.db_models import AnalysisProgress

        with SessionLocal() as db:
            db.query(AnalysisProgress).filter_by(
                document_id=document_id
            ).delete()
            db.commit()
    except Exception as e:
        logger.warning("progress_store.clear failed for %s: %s", document_id, e)
