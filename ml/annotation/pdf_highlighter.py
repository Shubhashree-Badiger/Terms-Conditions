"""
PDF Highlighter (Phase 10)
==========================
Adds highlight annotations to a COPY of the PDF for each successfully mapped
phrase, producing an annotated PDF that preserves the original text, layout
and searchability (NOT rasterized).

Rules honored:
  * Never modify the original PDF - we open it and save to a new path.
  * Highlight only meaningful, mapped phrases.
  * Color-code by importance level so HIGH clauses stand out.
  * Insert a one-line summary FreeText annotation below each clause's last
    highlight on its page (light-blue box, italic label).

Public API:
    highlight_phrase(page, bbox, level) -> annotation
    highlight_page(page, boxes) -> int                 # boxes: [(bbox, level), ...]
    generate_annotated_pdf(src_path, mappings, out_path,
                           clause_results=None) -> str

`mappings` is a flat list of phrase-mapping records, each:
    {
      "phrase": "...",
      "level": "HIGH" | "MEDIUM" | "LOW",   # importance level (optional)
      "locations": [ {"page": 4, "bbox": [x0,y0,x1,y1]}, ... ],
      "mapping_status": "mapped" | "failed"
    }
Only records with mapping_status starting 'mapped' are drawn.

`clause_results` (optional) is the list of per-clause dicts from the pipeline,
each carrying at minimum:
    {
      "clause_id": "...",
      "summary": "...",           # one-line summary text
      "important_phrases": [
          { "mapping_status": "mapped", "locations": [...] }, ...
      ]
    }
When provided, a compact summary label is inserted directly below the last
highlight of each clause on its page.
"""
from __future__ import annotations

import logging
import os
import textwrap
from typing import Dict, List, Optional, Tuple

import pymupdf

logger = logging.getLogger("analyzer.highlight")

# RGB colours in 0..1 range for highlight annotations
_LEVEL_COLORS = {
    "HIGH":   (1.0, 0.55, 0.55),   # red / salmon
    "MEDIUM": (1.0, 0.80, 0.40),   # orange
    "LOW":    (1.0, 0.95, 0.45),   # yellow
}
_DEFAULT_COLOR = (1.0, 0.95, 0.45)  # yellow

# Summary annotation appearance
_SUMMARY_FILL   = (0.87, 0.94, 1.0)   # light blue background
_SUMMARY_BORDER = (0.30, 0.55, 0.80)  # medium blue border
_SUMMARY_TEXT   = (0.05, 0.15, 0.35)  # dark blue text
_SUMMARY_FONT_SIZE = 7.5
_SUMMARY_PADDING   = 2.0              # points between last highlight and box top
_SUMMARY_HEIGHT    = 22.0             # points; enough for ~2 wrapped lines
_SUMMARY_MAX_CHARS = 110              # wrap summary text at this width


def _color_for_level(level: str) -> Tuple[float, float, float]:
    return _LEVEL_COLORS.get((level or "").upper(), _DEFAULT_COLOR)


def highlight_phrase(page: "pymupdf.Page", bbox: List[float], level: str = "LOW"):
    """Add a single highlight annotation on the given bbox.
    Returns the created annotation (or None on failure)."""
    try:
        rect = pymupdf.Rect(bbox)
        annot = page.add_highlight_annot(rect)
        annot.set_colors(stroke=_color_for_level(level))
        annot.update()
        return annot
    except Exception as e:
        logger.debug("Failed to highlight bbox %s on page %s: %s",
                     bbox, page.number, e)
        return None


def highlight_page(page: "pymupdf.Page", boxes: List[Tuple[List[float], str]]) -> int:
    """Highlight multiple boxes on one page. boxes = [(bbox, level), ...].
    Returns the count of successfully added annotations."""
    count = 0
    for bbox, level in boxes:
        if highlight_phrase(page, bbox, level) is not None:
            count += 1
    return count


def _insert_summary_annotation(
    page: "pymupdf.Page",
    summary_text: str,
    anchor_bbox: List[float],
) -> None:
    """Insert a FreeText summary box just below anchor_bbox on page.

    The box spans the full text-area width of the page and sits
    _SUMMARY_PADDING points below the bottom of anchor_bbox.
    """
    if not summary_text or not summary_text.strip():
        return

    page_rect = page.rect
    margin = 36.0           # 0.5 inch left/right margin for the label

    # Anchor bottom is anchor_bbox[3] (y1 in PyMuPDF's top-down coords)
    top_y    = anchor_bbox[3] + _SUMMARY_PADDING
    bottom_y = top_y + _SUMMARY_HEIGHT

    # Keep the box inside the page — if it would overflow the page bottom,
    # nudge it up so it stays visible.
    if bottom_y > page_rect.height - 4:
        bottom_y = page_rect.height - 4
        top_y    = bottom_y - _SUMMARY_HEIGHT

    rect = pymupdf.Rect(margin, top_y, page_rect.width - margin, bottom_y)

    # Wrap the summary text so it fits inside the box width.
    # _SUMMARY_MAX_CHARS is a character budget; actual wrapping is visual.
    wrapped = textwrap.fill(
        "📋 Summary: " + summary_text.strip(),
        width=_SUMMARY_MAX_CHARS,
    )

    try:
        annot = page.add_freetext_annot(
            rect,
            wrapped,
            fontsize=_SUMMARY_FONT_SIZE,
            fontname="helv",
            text_color=_SUMMARY_TEXT,
            fill_color=_SUMMARY_FILL,
            border_color=_SUMMARY_BORDER,
            align=pymupdf.TEXT_ALIGN_LEFT,
        )
        annot.update()
    except Exception as e:
        logger.debug("Could not insert summary annotation: %s", e)


def _build_clause_summary_map(
    clause_results: List[Dict],
) -> Dict[int, List[Tuple[List[float], str]]]:
    """Return a mapping of  page_index (0-based) ->
    [(anchor_bbox, summary_text), ...]  for every clause that has a
    non-empty summary and at least one mapped phrase.

    The anchor_bbox is the bounding box with the largest y1 (lowest on the
    page) among all mapped phrase locations for that clause on that page —
    i.e. the bottom of the last highlight.  The summary box is placed
    just below it.
    """
    # page_index -> list of (y1_bottom, bbox, summary)
    page_anchors: Dict[int, List[Tuple[float, List[float], str]]] = {}

    for clause in clause_results:
        summary = (clause.get("summary") or "").strip()
        if not summary:
            continue

        for phrase in clause.get("important_phrases", []):
            if not str(phrase.get("mapping_status", "")).startswith("mapped"):
                continue
            for loc in phrase.get("locations", []):
                page_no = loc.get("page")
                bbox    = loc.get("bbox")
                if page_no is None or not bbox:
                    continue
                page_idx = page_no - 1
                y1 = bbox[3]
                page_anchors.setdefault(page_idx, []).append((y1, bbox, summary))

    # For each page keep only the entry with the largest y1 per unique summary
    # (i.e. the bottom-most highlight of each clause on that page).
    result: Dict[int, List[Tuple[List[float], str]]] = {}
    for page_idx, entries in page_anchors.items():
        # group by summary text so each clause contributes one label per page
        seen: Dict[str, Tuple[float, List[float]]] = {}
        for y1, bbox, summary in entries:
            if summary not in seen or y1 > seen[summary][0]:
                seen[summary] = (y1, bbox)
        result[page_idx] = [(bbox, summary) for (_y1, bbox), summary
                            in ((v, k) for k, v in seen.items())]
    return result


def generate_annotated_pdf(
    src_path: str,
    mappings: List[Dict],
    out_path: str,
    clause_results: Optional[List[Dict]] = None,
) -> str:
    """Create an annotated copy of src_path with all mapped phrases highlighted
    and (optionally) a one-line summary label below each clause.

    Args:
        src_path:       path to the ORIGINAL PDF (never modified).
        mappings:       flat list of phrase-mapping records (see module docstring).
        out_path:       where to write the annotated PDF.
        clause_results: per-clause dicts from the pipeline (see module docstring).
                        When supplied, a compact summary FreeText annotation is
                        inserted below each clause's last highlight on each page.

    Returns:
        out_path on success.

    Raises:
        FileNotFoundError if src_path does not exist.
    """
    if not os.path.exists(src_path):
        raise FileNotFoundError(f"Source PDF not found: {src_path}")

    # --- 1. Group highlight boxes by page index (0-based) -----------------
    by_page: Dict[int, List[Tuple[List[float], str]]] = {}
    for m in mappings:
        if not str(m.get("mapping_status", "")).startswith("mapped"):
            continue
        level = m.get("level", "LOW")
        for loc in m.get("locations", []):
            page_no = loc.get("page")
            bbox = loc.get("bbox")
            if page_no is None or not bbox:
                continue
            by_page.setdefault(page_no - 1, []).append((bbox, level))

    # --- 2. Build per-page summary anchor map (if clause_results provided) -
    summary_map: Dict[int, List[Tuple[List[float], str]]] = {}
    if clause_results:
        summary_map = _build_clause_summary_map(clause_results)

    # --- 3. Open original, draw annotations, save to out_path -------------
    doc = pymupdf.open(src_path)   # a fresh handle; original file untouched
    total_highlights = 0
    total_summaries  = 0
    try:
        # Collect all pages that need any annotation.
        all_pages = set(by_page.keys()) | set(summary_map.keys())

        for page_index in all_pages:
            if not (0 <= page_index < len(doc)):
                continue
            page = doc.load_page(page_index)

            # Draw highlights first.
            if page_index in by_page:
                total_highlights += highlight_page(page, by_page[page_index])

            # Then insert summary labels below each clause's last highlight.
            if page_index in summary_map:
                for anchor_bbox, summary_text in summary_map[page_index]:
                    _insert_summary_annotation(page, summary_text, anchor_bbox)
                    total_summaries += 1

        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        # incremental=False + clean save; text stays selectable (no rasterization)
        doc.save(out_path, garbage=4, deflate=True)
    finally:
        doc.close()

    logger.info(
        "Annotated PDF written: %s (%d highlights, %d summary labels)",
        out_path, total_highlights, total_summaries,
    )
    return out_path
