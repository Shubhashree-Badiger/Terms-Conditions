"""
Accuracy Calculator  (consolidated project accuracy)
=====================================================
Measures HOW ACCURATELY the whole system works, against the human-labelled
answer keys in data/annotations/. It runs the real analysis pipeline on every
labelled document and reports, aggregated across ALL of them:

  * Phrase detection   -> Precision, Recall, F1   (important-word detection)
  * Summary quality    -> ROUGE-1 / ROUGE-2 / ROUGE-L
  * Coordinate mapping -> mapping success rate
  * A single OVERALL ACCURACY %  (transparent weighted blend, see below)

Only ACTUAL measured numbers are reported. If no answer key exists for a part,
that part is marked "not available" instead of being faked.

----------------------------------------------------------------------------
Answer keys (per document) live in data/annotations/:
    <document_id>.json             -> {"clauses": {"C001": ["gold phrase", ...]}}
    <document_id>_summaries.json   -> {"C001": "reference summary", ...}

Optional PDF mapping (so each answer key knows which PDF it came from):
    data/annotations/_pdf_map.json -> {"EDU_DOC_EVAL": "data/raw/Some.pdf"}
If missing, a sensible default PDF is used (the anti-ragging regulations doc).
----------------------------------------------------------------------------

Overall accuracy formula (documented, not magic):
    overall = 0.50 * phrase_F1
            + 0.30 * ROUGE-L
            + 0.20 * mapping_success_rate
Phrase detection is weighted highest because identifying the important words is
the project's core objective; summary quality and mapping support it.

Usage (from project root, with the venv python):
    python scripts/accuracy_report.py
    python scripts/accuracy_report.py --doc EDU_DOC_EVAL --pdf "data/raw/X.pdf"
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)

from ml.analysis_pipeline import AnalysisPipeline
from evaluation import phrase_metrics, summary_metrics, mapping_metrics

ANN = os.path.join(PROJECT_ROOT, "data", "annotations")
RAW = os.path.join(PROJECT_ROOT, "data", "raw")
META = os.path.join(PROJECT_ROOT, "data", "metadata")
DEFAULT_PDF = os.path.join(RAW, "Christ_University_Anti_Ragging_Regulations_Cleaned.pdf")


def _load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _pdf_for(document_id: str, override: str | None) -> str | None:
    """Resolve which PDF a given answer key was labelled against."""
    if override:
        return override if os.path.isabs(override) else os.path.join(PROJECT_ROOT, override)
    mapping = _load_json(os.path.join(ANN, "_pdf_map.json")) or {}
    if document_id in mapping:
        p = mapping[document_id]
        return p if os.path.isabs(p) else os.path.join(PROJECT_ROOT, p)
    return DEFAULT_PDF if os.path.exists(DEFAULT_PDF) else None


def _find_answer_keys(only_doc: str | None):
    """Return list of document_ids that have a phrase answer key."""
    ids = []
    for path in sorted(glob.glob(os.path.join(ANN, "*.json"))):
        name = os.path.basename(path)
        if name.endswith("_summaries.json") or name.startswith("_"):
            continue
        doc_id = name[:-5]  # strip .json
        if only_doc and doc_id != only_doc:
            continue
        gt = _load_json(path)
        if gt and gt.get("clauses"):
            ids.append(doc_id)
    return ids


def _predicted_phrases(result):
    return {c["clause_id"]: [p["text"] for p in c.get("important_phrases", [])]
            for c in result.get("clauses", [])}


def _predicted_summaries(result):
    return {c["clause_id"]: c.get("summary", "") for c in result.get("clauses", [])}


def main():
    ap = argparse.ArgumentParser(description="Consolidated accuracy report")
    ap.add_argument("--doc", help="evaluate only this document_id")
    ap.add_argument("--pdf", help="PDF path for the single document")
    args = ap.parse_args()

    print("=" * 72)
    print("  PROJECT ACCURACY REPORT")
    print("=" * 72)

    doc_ids = _find_answer_keys(args.doc)
    if not doc_ids:
        print("\nNo answer keys found in data/annotations/.")
        print("Create one first, e.g.:  python scripts/run_evaluation.py --seed")
        print("then verify/correct data/annotations/<id>.json and re-run this.")
        return

    print(f"\nAnswer keys found: {', '.join(doc_ids)}")
    print("Loading models (once)...")
    pipeline = AnalysisPipeline(use_semantic=True, use_t5=False)

    # aggregate counters
    tp = fp = fn = 0
    rouge_sum = {"rouge1": 0.0, "rouge2": 0.0, "rougeL": 0.0}
    rouge_docs = 0
    map_total = map_mapped = 0
    per_doc = []

    for doc_id in doc_ids:
        pdf = _pdf_for(doc_id, args.pdf)
        if not pdf or not os.path.exists(pdf):
            print(f"  ! skipping {doc_id}: PDF not found ({pdf})")
            continue

        result = pipeline.analyze_document(pdf, document_id=doc_id)
        if result.get("status") != "analyzed":
            print(f"  ! skipping {doc_id}: status={result.get('status')}")
            continue

        gt = _load_json(os.path.join(ANN, f"{doc_id}.json"))
        refs = _load_json(os.path.join(ANN, f"{doc_id}_summaries.json"))

        # phrase P/R/F1 (accumulate raw tp/fp/fn for a correct global F1)
        d_tp = d_fp = d_fn = 0
        for clause_id, gold in gt["clauses"].items():
            preds = _predicted_phrases(result).get(clause_id, [])
            c = phrase_metrics.evaluate_clause(preds, gold)
            d_tp += c["tp"]; d_fp += c["fp"]; d_fn += c["fn"]
        tp += d_tp; fp += d_fp; fn += d_fn
        d_prf = phrase_metrics.prf(d_tp, d_fp, d_fn)

        # mapping
        m = mapping_metrics.evaluate_mapping(result)
        map_total += m["total_phrases"]; map_mapped += m["mapped_phrases"]

        # summaries
        d_rouge = None
        if refs:
            d_rouge = summary_metrics.evaluate_summaries(_predicted_summaries(result), refs)
            if d_rouge:
                rouge_sum["rouge1"] += d_rouge["rouge1"]
                rouge_sum["rouge2"] += d_rouge["rouge2"]
                rouge_sum["rougeL"] += d_rouge["rougeL"]
                rouge_docs += 1

        per_doc.append({"document_id": doc_id, "phrase_prf": d_prf,
                        "mapping": {"rate": m["mapping_success_rate"]},
                        "rouge": d_rouge})

    # ---- global metrics ----
    phrase_global = phrase_metrics.prf(tp, fp, fn)
    map_rate = (map_mapped / map_total) if map_total else 0.0
    rouge_global = ({k: round(v / rouge_docs, 4) for k, v in rouge_sum.items()}
                    if rouge_docs else None)

    # ---- overall accuracy (documented blend) ----
    f1 = phrase_global["f1"]
    rougeL = rouge_global["rougeL"] if rouge_global else 0.0
    overall = 0.50 * f1 + 0.30 * rougeL + 0.20 * map_rate
    overall_pct = round(overall * 100, 2)

    # ---- print ----
    print("\n" + "-" * 72)
    print("  IMPORTANT-WORD DETECTION (phrases vs answer key)")
    print("-" * 72)
    print(f"    Precision : {phrase_global['precision']}")
    print(f"    Recall    : {phrase_global['recall']}")
    print(f"    F1        : {phrase_global['f1']}")
    print(f"    (tp={tp}  fp={fp}  fn={fn})")

    print("\n  SUMMARY QUALITY (ROUGE vs reference summaries)")
    if rouge_global:
        print(f"    ROUGE-1   : {rouge_global['rouge1']}")
        print(f"    ROUGE-2   : {rouge_global['rouge2']}")
        print(f"    ROUGE-L   : {rouge_global['rougeL']}")
    else:
        print("    not available (no reference summaries labelled)")

    print("\n  COORDINATE MAPPING")
    print(f"    Success rate : {round(map_rate * 100, 2)}%  ({map_mapped}/{map_total})")

    print("\n" + "=" * 72)
    print(f"  OVERALL ACCURACY : {overall_pct}%")
    print("  (0.50 x phrase-F1  +  0.30 x ROUGE-L  +  0.20 x mapping-rate)")
    print("=" * 72)

    # ---- save ----
    os.makedirs(META, exist_ok=True)
    out = os.path.join(META, "accuracy_report.json")
    report = {
        "overall_accuracy_percent": overall_pct,
        "formula": "0.50*phrase_F1 + 0.30*ROUGE_L + 0.20*mapping_rate",
        "phrase_detection": phrase_global,
        "summary_rouge": rouge_global,
        "mapping": {"success_rate_percent": round(map_rate * 100, 2),
                    "mapped": map_mapped, "total": map_total},
        "documents_evaluated": [d["document_id"] for d in per_doc],
        "per_document": per_doc,
    }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"\nSaved: {out}")


if __name__ == "__main__":
    main()
