"""
Highlight / Important-Word Detection Inspector
==============================================
A human-verification tool to CHECK what the system highlights. For any PDF (or
raw text file) it prints, clause by clause:

    - the clause text
    - every important phrase that was detected, with:
        * importance score and level (HIGH / MEDIUM / LOW)
        * why it was chosen: constraint_type (threshold/condition/consequence/
          emphasis/...) and domain category
        * risk type + risk level
        * whether it was successfully located (mapping status / offsets)
    - for text mode: the 4-way clause classification (Risky/Compulsory/...)

It also prints a per-document summary (counts by level, by constraint type,
mapping success) so you can judge highlight QUALITY at a glance, and can write
a color-coded HTML report for a visual check in the browser.

Usage (project root, venv python):
    # inspect a PDF
    python scripts/inspect_highlights.py "data/raw/Some.pdf"
    # inspect a PDF and also write an HTML report
    python scripts/inspect_highlights.py "data/raw/Some.pdf" --html out.html
    # inspect raw text from a file (uses the real-time text pipeline)
    python scripts/inspect_highlights.py --text notes.txt
    # limit how many clauses are shown
    python scripts/inspect_highlights.py "data/raw/Some.pdf" --max 15
"""
from __future__ import annotations

import argparse
import html
import os
import sys
from collections import Counter

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)

from ml.analysis_pipeline import AnalysisPipeline


def _analyze_pdf(path):
    pipe = AnalysisPipeline(use_semantic=True, use_t5=False)
    return pipe.analyze_document(path, document_id="INSPECT"), pipe


def _analyze_text(path, pipe=None):
    from ml.text_pipeline import TextAnalysisPipeline
    if pipe is None:
        pipe = AnalysisPipeline(use_semantic=True, use_t5=False)
    tp = TextAnalysisPipeline(pipe.scorer, pipe.summarizer, pipe.phrase_extractor)
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        text = f.read()
    return tp.analyze_text(text)


def _phrase_located(p, is_text):
    if is_text:
        return bool(p.get("offsets"))
    return bool(p.get("locations"))


def print_report(result, is_text, max_clauses):
    clauses = result.get("clauses", [])
    shown = 0
    level_counts = Counter()
    ctype_counts = Counter()
    located = total = 0

    print("=" * 78)
    print(f"  HIGHLIGHT INSPECTION  -  {result.get('document_id', 'text')}")
    print("=" * 78)
    print(f"  status: {result.get('status')}   clauses: {result.get('total_clauses')}")
    if is_text and result.get("category_counts"):
        print(f"  clause categories: {result['category_counts']}")

    for c in clauses:
        phrases = c.get("important_phrases", [])
        for p in phrases:
            total += 1
            level_counts[p.get("level", "?")] += 1
            ctype_counts[p.get("constraint_type") or "plain"] += 1
            if _phrase_located(p, is_text):
                located += 1
        if not phrases:
            continue
        if shown >= max_clauses:
            continue
        shown += 1
        cat = f"  [{c.get('category')}]" if is_text and c.get("category") else ""
        print("\n" + "-" * 78)
        print(f"  {c.get('clause_id')}{cat}  (page {c.get('page_start', '-')})")
        print("  CLAUSE:", (c.get("clause_text", "")[:200].replace("\n", " ")))
        if c.get("summary"):
            print("  SUMMARY:", c["summary"][:160])
        print("  HIGHLIGHTED WORDS:")
        for p in phrases:
            loc = "OK " if _phrase_located(p, is_text) else "???"
            risk = ""
            if p.get("risk_type"):
                risk = f" risk={p.get('risk_type')}/{p.get('risk_level')}"
            why = p.get("constraint_type") or p.get("category") or "centrality"
            print(f"    [{loc}] {p.get('level', '?'):<6} {p.get('score', 0):.2f}  "
                  f"{p.get('text', '')[:52]:<52} why={why}{risk}")

    print("\n" + "=" * 78)
    print("  SUMMARY")
    print("-" * 78)
    print(f"  total highlighted phrases : {total}")
    print(f"  located (mappable)        : {located}/{total}"
          f"  ({round(located / total * 100, 1) if total else 0}%)")
    print(f"  by level                  : {dict(level_counts)}")
    print(f"  by reason (constraint)    : {dict(ctype_counts)}")
    print("=" * 78)


def _level_color(level, risk_level):
    if risk_level == "HIGH":
        return "#e5484d", "#fff"
    if level == "HIGH":
        return "#ffd1d4", "#000"
    if level == "MEDIUM":
        return "#ffe3bf", "#000"
    return "#fff3bf", "#000"


def write_html(result, is_text, out_path):
    rows = []
    for c in result.get("clauses", []):
        phrases = c.get("important_phrases", [])
        if not phrases:
            continue
        chips = []
        for p in phrases:
            bg, fg = _level_color(p.get("level"), p.get("risk_level"))
            why = p.get("constraint_type") or p.get("category") or "centrality"
            chips.append(
                f'<span class="chip" style="background:{bg};color:{fg}" '
                f'title="score={p.get("score")} why={why}">'
                f'{html.escape(str(p.get("text", "")))}</span>'
            )
        cat = f' <em>[{html.escape(str(c.get("category")))}]</em>' if is_text and c.get("category") else ""
        rows.append(
            f'<div class="clause"><div class="cid">{html.escape(str(c.get("clause_id")))}{cat}</div>'
            f'<div class="ctext">{html.escape(c.get("clause_text", "")[:600])}</div>'
            f'<div class="chips">{" ".join(chips)}</div>'
            f'<div class="sum">{html.escape(c.get("summary", "") or "")}</div></div>'
        )
    doc = f"""<!doctype html><html><head><meta charset="utf-8">
<title>Highlight Inspection</title>
<style>
 body{{font-family:Segoe UI,Arial,sans-serif;max-width:900px;margin:24px auto;color:#222}}
 h1{{font-size:20px}}
 .clause{{border:1px solid #eee;border-radius:10px;padding:12px 14px;margin:12px 0;background:#fafafa}}
 .cid{{font-weight:700;color:#3b5bdb;margin-bottom:4px}}
 .ctext{{white-space:pre-wrap;color:#333;margin-bottom:8px}}
 .chips{{margin-bottom:6px}}
 .chip{{display:inline-block;padding:2px 8px;border-radius:14px;margin:2px;font-size:13px}}
 .sum{{color:#666;font-style:italic;font-size:13px}}
</style></head><body>
<h1>Highlight / Important-Word Inspection &mdash; {html.escape(str(result.get('document_id','text')))}</h1>
<p>status: {html.escape(str(result.get('status')))} &middot; clauses: {result.get('total_clauses')}</p>
{''.join(rows)}
</body></html>"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(doc)
    print(f"\nHTML report written: {out_path}")


def main():
    ap = argparse.ArgumentParser(description="Inspect what the system highlights")
    ap.add_argument("pdf", nargs="?", help="PDF file to inspect")
    ap.add_argument("--text", help="raw .txt file to inspect (real-time text pipeline)")
    ap.add_argument("--html", help="also write a color-coded HTML report to this path")
    ap.add_argument("--max", type=int, default=25, help="max clauses to print (default 25)")
    args = ap.parse_args()

    if not args.pdf and not args.text:
        print("Provide a PDF path or --text file. See --help.")
        return

    print("Loading models (once)...")
    if args.text:
        result = _analyze_text(args.text)
        is_text = True
    else:
        pdf = args.pdf if os.path.isabs(args.pdf) else os.path.join(PROJECT_ROOT, args.pdf)
        if not os.path.exists(pdf):
            print("PDF not found:", pdf)
            return
        result, _ = _analyze_pdf(pdf)
        is_text = False

    if result.get("status") not in ("analyzed",):
        print("Could not analyze; status:", result.get("status"),
              result.get("message", ""))
        return

    print_report(result, is_text, args.max)
    if args.html:
        out = args.html if os.path.isabs(args.html) else os.path.join(PROJECT_ROOT, args.html)
        write_html(result, is_text, out)


if __name__ == "__main__":
    main()
