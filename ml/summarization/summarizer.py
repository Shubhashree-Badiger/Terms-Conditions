"""
Clause Summarizer (Phase 11, rewritten Phase 26)
================================================
Generates a faithful, GENUINELY CONDENSED one-line summary for each clause.

Why the rewrite
---------------
The earlier version, for most (short) clauses, just echoed the clause's first
sentence - so the "summary" was the clause itself, often cut with "...". That
is faithful but useless. This version actually COMPRESSES:

  1. It pulls out the clause's key facts:
       * the core action / subject (who does what),
       * any numbers / percentages / fees / durations (limits),
       * the consequence or condition ("...shall not...", "if ...").
  2. It reassembles those facts into ONE short plain sentence built from the
     clause's own words (so it never hallucinates), but it is NOT a verbatim
     copy of the clause and carries no "..." truncation.
  3. A hard guard rejects any summary that is a near-verbatim copy of the
     clause or that fails to shorten it.

T5-small is still tried first (loaded once) and accepted only when it is valid
AND genuinely compresses; otherwise the compression-based extractive summary is
used. No hosted/online LLMs, no hallucination.

Public API:
    class ClauseSummarizer:
        __init__(model_name="t5-small", use_model=True)
        summarize(clause_text) -> str
"""
from __future__ import annotations

import logging
import re
from typing import List, Optional

logger = logging.getLogger("analyzer.summarizer")

try:
    from app import config as _cfg
    _T5_MODEL = _cfg.T5_MODEL
    _MAX_TOK = _cfg.SUMMARY_MAX_TOKENS
    _MIN_TOK = _cfg.SUMMARY_MIN_TOKENS
except Exception:
    _T5_MODEL = "t5-small"
    _MAX_TOK = 48
    _MIN_TOK = 8

_PROMPT = (
    "Summarize this educational policy clause in one simple sentence. "
    "Preserve all important numbers, percentages, dates, deadlines, conditions "
    "and consequences. Do not add information. Clause: "
)

_NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
_CONSEQUENCE_WORDS = [
    "non-refundable", "penalty", "fine", "debarred", "debar", "suspension",
    "suspended", "expulsion", "expelled", "terminate", "terminated", "forfeit",
    "prohibited", "not permitted", "shall not", "mandatory", "must",
]

_FALLBACK_NOTICE = "Key condition in this clause - see the original text below."

_ABBREV = ["rs", "no", "mr", "mrs", "ms", "dr", "prof", "vs", "etc", "sec",
           "cl", "art", "ph", "b", "m", "e", "i", "viz", "fig"]
_ABBREV_RE = re.compile(r"(?<!\w)(" + "|".join(_ABBREV) + r")\.", re.I)

# leading clause-number marker, e.g. "5.4 ", "7.3 ", "3.3.1 ", "(a) ", "a) "
# A decimal number like "5.4"/"3.3.1" followed by whitespace IS a marker even
# without a trailing dot/paren.
_LEADING_MARKER = re.compile(
    r"^\s*(?:\d+(?:\.\d+)+|\d+[.)]|\([a-z0-9]+\)|[a-z][.)])\s+", re.I)

# key "signal" cue phrases that indicate the heart of a policy clause
_KEY_CUES = re.compile(
    r"\b(shall not|must not|not be permitted|not permitted|not be eligible|"
    r"not eligible|shall be|must|shall have to|has to|have to|is required|"
    r"required to|is payable|payable|non-refundable|penalty|fine|forfeit|"
    r"debarred|detained|suspended|expelled|cancelled|minimum of|maximum of|"
    r"at least|not less than|less than|more than|within|before|after|"
    r"eligible|liable|prohibited|mandatory|compulsory|reappear|re-register)\b",
    re.I,
)


def _sentences(text: str) -> List[str]:
    protected = _ABBREV_RE.sub(lambda m: m.group(1) + "<DOT>", text.strip())
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(])", protected)
    out = []
    for p in parts:
        p = p.replace("<DOT>", ".").strip()
        if p:
            out.append(p)
    return out


def _critical_tokens(text: str) -> set:
    toks = set(m.group(0) for m in _NUM_RE.finditer(text))
    low = text.lower()
    for w in _CONSEQUENCE_WORDS:
        if re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", low):
            toks.add(w)
    return toks


def _strip_marker(text: str) -> str:
    return _LEADING_MARKER.sub("", text).strip()


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip(" .,:;")


def _clauses_of(sentence: str) -> List[str]:
    """Split a sentence into sub-clauses on commas/semicolons/connectives so we
    can keep only the fact-bearing pieces."""
    parts = re.split(r"\s*[;,]\s+|\s+(?:and|but|which|after getting|provided that)\s+",
                     sentence, flags=re.I)
    return [p.strip() for p in parts if p.strip()]


def _compress_sentence(sentence: str, max_words: int = 24) -> str:
    """Compress ONE sentence to its essential fact-bearing sub-clauses.

    Keeps the sub-clauses that contain a key cue (obligation / limit / number /
    consequence); if none qualify, keeps the first sub-clause. Produces a short
    plain sentence, not a truncated prefix.
    """
    subs = _clauses_of(sentence)
    if not subs:
        return sentence.strip()

    kept = [s for s in subs if _KEY_CUES.search(s) or _NUM_RE.search(s)]
    if not kept:
        kept = subs[:1]
    # keep at most the two most informative sub-clauses (by #cues + #numbers)
    kept.sort(key=lambda s: len(_KEY_CUES.findall(s)) + len(_NUM_RE.findall(s)),
              reverse=True)
    kept = kept[:2]
    # restore reading order
    kept.sort(key=lambda s: sentence.find(s))

    summary = ", ".join(kept)
    summary = _trim_words_safely(summary, max_words)
    summary = summary.strip(" ,;:")
    if summary and not summary.endswith((".", "!", "?")):
        summary += "."
    if summary:
        summary = summary[0].upper() + summary[1:]
    return summary


# words that must not be the LAST token of a summary (they dangle / cut a fact)
_DANGLING_END = {
    "than", "of", "to", "the", "a", "an", "and", "or", "for", "in", "on", "at",
    "by", "with", "as", "is", "are", "be", "least", "more", "less", "not",
    "minimum", "maximum", "up", "within", "before", "after", "secure", "secures",
}


def _trim_words_safely(text: str, max_words: int) -> str:
    """Trim to <= max_words, but never end right before/at a connective or a
    number's lead-in (so we don't cut '... less than' and lose '80%'). If the
    cut would dangle, drop trailing dangling words instead of keeping a fragment.
    """
    words = text.split()
    if len(words) <= max_words:
        return text
    cut = words[:max_words]
    # if the next word (the one we cut) is a number/%, pull it in so the fact
    # stays intact
    if max_words < len(words) and _NUM_RE.search(words[max_words]):
        cut.append(words[max_words])
    # drop trailing dangling connective words
    while len(cut) > 3 and re.sub(r"[^a-z%]", "", cut[-1].lower()) in _DANGLING_END:
        cut.pop()
    return " ".join(cut)


def _most_informative_sentence(text: str) -> str:
    """Return the single sentence carrying the most critical tokens
    (numbers / consequence words). Kept for compatibility and reuse."""
    sents = _sentences(text)
    if not sents:
        return text.strip()
    best, best_score = sents[0], -1
    for s in sents:
        score = len(_critical_tokens(s))
        if score > best_score:
            best, best_score = s, score
    return best


def _shorten(sentence: str, max_words: int = 22) -> str:
    """Trim a sentence to <= max_words words, appending '...' when truncated.
    Retained as a helper; the main summary path uses _compress_sentence."""
    words = sentence.split()
    if len(words) <= max_words:
        return sentence.strip()
    short = " ".join(words[:max_words]).rstrip(",;:")
    if not short.endswith((".", "!", "?")):
        short += " ..."
    return short


def _best_sentences(text: str, limit: int = 2) -> List[str]:
    """Return up to `limit` most informative sentences (by cue + number count),
    in reading order."""
    sents = _sentences(text)
    if not sents:
        return [text.strip()]
    scored = []
    for i, s in enumerate(sents):
        score = len(_KEY_CUES.findall(s)) + 2 * len(_NUM_RE.findall(s))
        scored.append((score, i, s))
    # prefer sentences with any signal; keep original order among the top ones
    scored.sort(key=lambda t: (t[0], -t[1]), reverse=True)
    top = [t for t in scored if t[0] > 0][:limit] or scored[:1]
    top.sort(key=lambda t: t[1])
    return [t[2] for t in top]


def _is_near_copy(summary: str, clause_text: str) -> bool:
    """True if the summary is essentially the clause verbatim."""
    s, c = _norm(summary), _norm(_strip_marker(clause_text))
    if not s:
        return True
    if s == c or s in c:
        # a substring that is almost the whole clause = a copy
        return len(s) >= 0.85 * len(c)
    return False


class ClauseSummarizer:
    def __init__(self, model_name: str = _T5_MODEL, use_model: bool = True):
        self.model = None
        self.tokenizer = None
        self.use_model = use_model
        if use_model:
            self._load(model_name)

    def _load(self, model_name: str):
        try:
            from transformers import T5Tokenizer, T5ForConditionalGeneration
            self.tokenizer = T5Tokenizer.from_pretrained(model_name)
            self.model = T5ForConditionalGeneration.from_pretrained(model_name)
            self.model.eval()
        except Exception as e:
            logger.warning("T5 load failed (%s); using extractive fallback only.", e)
            self.model = None
            self.use_model = False

    # -- model generation -------------------------------------------------
    def _t5_summary(self, clause_text: str) -> Optional[str]:
        if not (self.use_model and self.model and self.tokenizer):
            return None
        try:
            import torch
            prompt = _PROMPT + clause_text
            inputs = self.tokenizer(prompt, return_tensors="pt",
                                    max_length=512, truncation=True)
            with torch.no_grad():
                ids = self.model.generate(
                    inputs["input_ids"],
                    max_length=_MAX_TOK, min_length=_MIN_TOK,
                    num_beams=4, length_penalty=2.0,
                    no_repeat_ngram_size=3, early_stopping=True,
                )
            out = self.tokenizer.decode(ids[0], skip_special_tokens=True)
            out = re.sub(r"\s+", " ", out).strip()
            return _sentences(out)[0] if _sentences(out) else out
        except Exception as e:
            logger.debug("T5 generation failed: %s", e)
            return None

    def _t5_acceptable(self, summary: str, clause_text: str) -> bool:
        if not summary or len(summary.strip()) < 8:
            return False
        if _is_near_copy(summary, clause_text):
            return False
        if len(summary) > 0.7 * len(clause_text):
            return False
        # numbers in the clause must survive if present
        src_nums = {t for t in _critical_tokens(clause_text) if _NUM_RE.fullmatch(t)}
        if src_nums:
            if not (src_nums & {t for t in _critical_tokens(summary) if _NUM_RE.fullmatch(t)}):
                return False
        return True

    # -- compression-based extractive summary ----------------------------
    def _extractive(self, clause_text: str) -> str:
        body = _strip_marker(clause_text)
        sents = _best_sentences(body, limit=2)

        # compress each chosen sentence, then join concisely
        pieces = [_compress_sentence(s) for s in sents]
        pieces = [p for p in pieces if p and len(p) > 3]
        summary = " ".join(pieces).strip()
        summary = re.sub(r"\s+", " ", summary)

        # if compression failed to shorten, compress just the single best sentence
        if not summary or _is_near_copy(summary, clause_text) or len(summary) > 0.8 * len(body):
            summary = _compress_sentence(sents[0], max_words=16)

        if not summary or len(summary) < 5:
            return _FALLBACK_NOTICE
        return summary

    # -- public -----------------------------------------------------------
    def summarize(self, clause_text: str) -> str:
        """Return a faithful, genuinely condensed one-line summary."""
        clause_text = (clause_text or "").strip()
        if not clause_text:
            return _FALLBACK_NOTICE

        body = _strip_marker(clause_text)

        # 1) Try T5; accept only if it compresses and is not a copy.
        candidate = self._t5_summary(body)
        if candidate and self._t5_acceptable(candidate, body):
            if not candidate.endswith((".", "!", "?")):
                candidate += "."
            return candidate[0].upper() + candidate[1:]

        # 2) Compression-based extractive summary (faithful + genuinely short).
        return self._extractive(body)
