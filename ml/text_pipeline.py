"""
Real-time TEXT Analysis Pipeline (Phase 24 - browser extension backend)
=======================================================================
The PDF pipeline (ml/analysis_pipeline.py) maps phrases to PDF pixel
coordinates. The browser extension instead works on the RAW TEXT of a live web
page (Terms & Conditions, privacy policy, etc.), so this pipeline:

  1. Cleans + segments the incoming text into clauses.
  2. Extracts & scores important phrases (same NLP core: YAKE + domain lexicon
     + constraint/condition detection + SBERT centrality + risk scoring).
  3. Returns CHARACTER OFFSETS (not PDF coordinates) for every important phrase,
     relative to the ORIGINAL text sent by the extension, so the content script
     can wrap/highlight the exact words in the DOM.
  4. Classifies every clause into the four categories from the project PPT:
         Risky  -> carries a real risk (penalty, data sharing, auto-renew, ...)
         Compulsory -> an obligation the user MUST follow (must/shall/mandatory)
         Important  -> notable but not risky/compulsory (high importance score)
         Normal     -> everything else
  5. Produces a one-line summary per clause.

Models are loaded ONCE (shared with the singleton in pipeline_service).

Public API:
    class TextAnalysisPipeline:
        __init__(scorer, summarizer, phrase_extractor)
        analyze_text(text) -> dict
"""
from __future__ import annotations

import logging
import re
import time
from typing import Dict, List, Optional

from ml.preprocessing.text_preprocessor import (
    normalize_unicode, collapse_whitespace,
)
from ml.clause_segmentation.clause_segmenter import segment_clauses, filter_toc, assign_clause_ids
from ml.importance.constraint_extractor import extract_constraints  # noqa: F401 (used via extractor)

logger = logging.getLogger("analyzer.text_pipeline")

# Risk / obligation cue words used for 4-way clause classification.
_COMPULSORY_CUES = re.compile(
    r"\b(?:must|shall|mandatory|compulsory|required|obliged|obligation|"
    r"have to|has to|are required|is required|agree to|consent to)\b", re.I)
_RISK_CUES = re.compile(
    r"\b(?:penalt(?:y|ies)|fine|non-?refundable|forfeit|liable|liability|"
    r"terminat|suspend|expel|expulsion|debar|prohibited|auto(?:matic)?[- ]?renew|"
    r"renew automatically|data shar|third part|personal data|disclos|"
    r"waive|waiver|no refund|cancellation fee|hidden|arbitration|indemnif)\b", re.I)


class TextAnalysisPipeline:
    def __init__(self, scorer, summarizer, phrase_extractor,
                 min_score: float = None, top_phrases_per_clause: int = None):
        self.scorer = scorer
        self.summarizer = summarizer
        self.phrase_extractor = phrase_extractor
        # default to the tuned selection thresholds from config
        try:
            from app import config as _cfg
            cfg_min = getattr(_cfg, "ANALYZE_MIN_SCORE", 0.30)
            cfg_top = getattr(_cfg, "ANALYZE_TOP_PHRASES", 8)
        except Exception:
            cfg_min, cfg_top = 0.30, 8
        self.min_score = cfg_min if min_score is None else min_score
        self.top_k = cfg_top if top_phrases_per_clause is None else top_phrases_per_clause

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _clean(text: str) -> str:
        text = normalize_unicode(text or "")
        # keep newlines (clause segmenter uses them), just tidy spacing
        text = collapse_whitespace(text)
        return text

    @staticmethod
    def _segment(text: str) -> List[Dict]:
        """Segment raw text into clauses using the shared segmenter.

        The segmenter expects pages with 'normalized_text'. We feed the whole
        text as a single page, then drop table-of-contents-like lines.
        """
        pages = [{"page_number": 1, "normalized_text": text}]
        clauses = segment_clauses(pages)
        clauses = filter_toc(clauses)
        return assign_clause_ids(clauses)

    @staticmethod
    def _find_offsets(haystack: str, needle: str, region_start: int = 0) -> List[Dict]:
        """Find the character span of `needle` in `haystack` (case-insensitive),
        preferring a WHOLE-WORD match at/after region_start. Returns [{start,end}]
        or [] if it cannot be located (so we never emit a bogus highlight)."""
        if not needle or len(needle.strip()) < 2:
            return []
        hl = haystack.lower()
        nl = needle.lower()

        # 1) whole-word search within the clause region, then anywhere
        pattern = re.compile(r"(?<!\w)" + re.escape(nl) + r"(?!\w)")
        for start_at in (region_start, 0):
            m = pattern.search(hl, start_at)
            if m:
                return [{"start": m.start(), "end": m.end()}]

        # 2) plain substring within the region, then anywhere (word boundary may
        #    fail for phrases ending in punctuation like "Rs. 500")
        for start_at in (region_start, 0):
            idx = hl.find(nl, start_at)
            if idx >= 0:
                return [{"start": idx, "end": idx + len(needle)}]
        return []

    @staticmethod
    def _classify_clause(clause_text: str, phrases: List[Dict]) -> str:
        """Four-way clause classification from the project PPT:
        Risky / Compulsory / Important / Normal."""
        has_risk = any(p.get("risk_level") in ("HIGH", "MEDIUM") and p.get("risk_type")
                       for p in phrases) or bool(_RISK_CUES.search(clause_text))
        has_oblig = bool(_COMPULSORY_CUES.search(clause_text))
        top_level = max((p.get("score", 0.0) for p in phrases), default=0.0)

        if has_risk:
            return "Risky"
        if has_oblig:
            return "Compulsory"
        if top_level >= 0.5 or any(p.get("level") == "HIGH" for p in phrases):
            return "Important"
        return "Normal"

    # -- public -----------------------------------------------------------
    def analyze_text(self, text: str) -> Dict:
        """Analyze raw page text and return clauses + highlights with char offsets."""
        t0 = time.time()
        original = text or ""
        cleaned = self._clean(original)
        if len(cleaned.strip()) < 20:
            return {"status": "empty", "message": "Not enough text to analyze.",
                    "clauses": [], "highlights": []}

        clauses = self._segment(cleaned)

        clause_results: List[Dict] = []
        all_highlights: List[Dict] = []
        counts = {"Risky": 0, "Compulsory": 0, "Important": 0, "Normal": 0}
        search_cursor = 0

        for clause in clauses:
            clause_text = clause.get("clause_text", "")
            if not clause_text.strip():
                continue
            # Drop a leading clause-number marker ("1.", "3.2", "(a)") from the
            # text used for NLP/summary - it is kept separately in clause_number
            # and otherwise confuses sentence splitting and summarization.
            clause_text = re.sub(r"^\s*(?:\d+(?:\.\d+)*|\([a-z0-9]+\)|[a-z])[.)]\s+",
                                 "", clause_text, flags=re.IGNORECASE)

            # locate the clause itself in the ORIGINAL text for offset anchoring
            region_start = 0
            pos = original.lower().find(clause_text[:40].lower(), search_cursor)
            if pos < 0:
                pos = original.lower().find(clause_text[:40].lower())
            if pos >= 0:
                region_start = pos
                search_cursor = pos + 1

            try:
                candidates = self.phrase_extractor.extract(clause_text)
                scored = self.scorer.score_candidates(candidates, clause_text)
                important = [s for s in scored if s["score"] >= self.min_score][:self.top_k]
            except Exception as e:
                logger.warning("Text clause scoring failed: %s", e)
                important = []

            phrases_out = []
            used_spans: List[tuple] = []
            for s in important:
                offsets = self._find_offsets(original, s["phrase"], region_start)
                if not offsets:
                    # could not be located in the live text -> cannot highlight
                    continue
                off = offsets[0]
                # skip a span that overlaps an already-highlighted one
                if any(not (off["end"] <= a or off["start"] >= b) for a, b in used_spans):
                    continue
                used_spans.append((off["start"], off["end"]))
                item = {
                    "text": s["phrase"],
                    "score": s["score"],
                    "level": s["level"],
                    "category": s.get("category"),
                    "constraint_type": s.get("constraint_type"),
                    "risk_type": s.get("risk_type"),
                    "risk_level": s.get("risk_level"),
                    "offsets": offsets,
                }
                phrases_out.append(item)
                all_highlights.append({
                    "clause_id": clause["clause_id"],
                    "text": s["phrase"],
                    "level": s["level"],
                    "risk_level": s.get("risk_level"),
                    "start": off["start"],
                    "end": off["end"],
                })

            try:
                summary = self.summarizer.summarize(clause_text)
            except Exception:
                summary = ""

            category = self._classify_clause(clause_text, phrases_out)
            counts[category] = counts.get(category, 0) + 1

            clause_results.append({
                "clause_id": clause["clause_id"],
                "clause_number": clause.get("clause_number", ""),
                "clause_text": clause_text,
                "category": category,
                "summary": summary,
                "important_phrases": phrases_out,
            })

        return {
            "status": "analyzed",
            "processing_seconds": round(time.time() - t0, 2),
            "total_clauses": len(clause_results),
            "category_counts": counts,
            "highlights": all_highlights,
            "clauses": clause_results,
        }
