"""
Threshold + weight sweep  (tunes the model against the real answer keys)
========================================================================
Finds the (min_score, top_phrases_per_clause) that maximize phrase-detection
F1 across ALL labelled documents in data/annotations/ (matching production:
semantic scoring ON).

How it works (efficient):
  1. For each labelled document, run extract -> segment -> phrase-extract ->
     score ONCE, keeping the full sorted candidate list per clause.
  2. Re-apply every (min_score, top_k) filter to those cached scores and
     evaluate Precision/Recall/F1 against the human answer key.
  3. Print a table and the best setting; optionally write it into
     configs/model_config.json with --apply.

Usage (project root, venv python):
    python scripts/tune_thresholds.py
    python scripts/tune_thresholds.py --apply      # write best setting to config
"""
import argparse
import glob
import json
import os
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, PROJECT_ROOT)

from ml.preprocessing.pdf_extractor import extract_pdf
from ml.preprocessing.text_preprocessor import preprocess_document
from ml.clause_segmentation.clause_segmenter import segment_document  # noqa
from ml.clause_segmentation.clause_segmenter import segment_document
from ml.importance.phrase_extractor import PhraseExtractor
from ml.importance.importance_scorer import ImportanceScorer
from evaluation import phrase_metrics

ANN = os.path.join(PROJECT_ROOT, "data", "annotations")
CFG = os.path.join(PROJECT_ROOT, "configs", "model_config.json")
DEFAULT_PDF = os.path.join(PROJECT_ROOT, "data", "raw",
                           "Christ_University_Anti_Ragging_Regulations_Cleaned.pdf")

MIN_SCORES = [0.40, 0.35, 0.30, 0.28, 0.25, 0.22, 0.20]
TOP_KS = [6, 8, 10, 12, 15]


def _load(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _answer_keys():
    out = []
    for p in sorted(glob.glob(os.path.join(ANN, "*.json"))):
        n = os.path.basename(p)
        if n.endswith("_summaries.json") or n.startswith("_"):
            continue
        gt = _load(p)
        if gt and gt.get("clauses"):
            out.append((n[:-5], gt["clauses"]))
    return out


def _pdf_for(doc_id):
    mp = _load(os.path.join(ANN, "_pdf_map.json")) or {}
    if doc_id in mp:
        p = mp[doc_id]
        return p if os.path.isabs(p) else os.path.join(PROJECT_ROOT, p)
    return DEFAULT_PDF


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true",
                    help="write the best setting into configs/model_config.json")
    args = ap.parse_args()

    keys = _answer_keys()
    if not keys:
        print("No answer keys in data/annotations/.")
        return
    print("Answer keys:", ", ".join(k for k, _ in keys))
    print("Loading model + scoring every labelled clause once...")

    extractor = PhraseExtractor()
    scorer = ImportanceScorer(use_semantic=True)

    # cache: doc_id -> {clause_id -> sorted scored phrases}
    cache = {}
    gts = {}
    for doc_id, gt in keys:
        pdf = _pdf_for(doc_id)
        if not os.path.exists(pdf):
            print(f"  ! {doc_id}: PDF not found, skipping")
            continue
        pp = preprocess_document(extract_pdf(pdf))
        clauses = segment_document(pp)
        scored_by_clause = {}
        for c in clauses:
            if c["clause_id"] in gt:
                cands = extractor.extract(c["clause_text"])
                scored_by_clause[c["clause_id"]] = scorer.score_candidates(
                    cands, c["clause_text"])
        cache[doc_id] = scored_by_clause
        gts[doc_id] = gt
        print(f"  scored {doc_id}: {len(scored_by_clause)} labelled clauses")

    def evaluate(min_score, top_k):
        tp = fp = fn = 0
        for doc_id, scored_by_clause in cache.items():
            predicted = {}
            for cid, scored in scored_by_clause.items():
                predicted[cid] = [s["phrase"] for s in scored
                                  if s["score"] >= min_score][:top_k]
            for cid, gold in gts[doc_id].items():
                c = phrase_metrics.evaluate_clause(predicted.get(cid, []), gold)
                tp += c["tp"]; fp += c["fp"]; fn += c["fn"]
        return phrase_metrics.prf(tp, fp, fn)

    print("\nSweep (across ALL answer keys, semantic ON):")
    print(f"{'min_score':>9} {'top_k':>6} {'precision':>10} {'recall':>8} {'f1':>8}")
    print("-" * 46)
    combos = []
    for ms in MIN_SCORES:
        for tk in TOP_KS:
            r = evaluate(ms, tk)
            combos.append((ms, tk, r))
            print(f"{ms:>9.2f} {tk:>6} {r['precision']:>10.3f} "
                  f"{r['recall']:>8.3f} {r['f1']:>8.3f}")

    best = max(combos, key=lambda x: x[2]["f1"])
    ms, tk, r = best
    print("-" * 46)
    print(f"BEST F1: min_score={ms}, top_k={tk} -> "
          f"P={r['precision']:.3f} R={r['recall']:.3f} F1={r['f1']:.3f}")

    if args.apply:
        cfg = _load(CFG) or {}
        cfg.setdefault("phrase_selection", {})
        cfg["phrase_selection"]["min_score"] = ms
        cfg["phrase_selection"]["top_phrases_per_clause"] = tk
        cfg["phrase_selection"]["_comment"] = (
            f"Tuned by scripts/tune_thresholds.py against answer keys "
            f"-> best F1={r['f1']:.3f} at min_score={ms}, top_k={tk}.")
        with open(CFG, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        print(f"\nApplied to {CFG}. Also update backend/app/config.py "
              f"(ANALYZE_MIN_SCORE={ms}, ANALYZE_TOP_PHRASES={tk}).")


if __name__ == "__main__":
    main()
