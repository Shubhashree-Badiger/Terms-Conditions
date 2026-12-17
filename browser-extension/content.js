/* global chrome */
/*
 * T&C Analyzer - content script
 * -----------------------------
 * Runs on every page. Responsibilities:
 *   1. Extract the visible page text (and keep a map from character offsets
 *      back to the DOM text nodes, so we can highlight exact ranges).
 *   2. On request (from the popup) OR auto-detect, send the text to the
 *      backend /api/analyze-text endpoint.
 *   3. Highlight the returned clause phrases inline, colored by risk level,
 *      and show a floating summary panel with the 4-way clause breakdown.
 *
 * Offset model: the backend returns {start,end} character offsets computed on
 * the SAME text string we build in buildTextIndex(). We therefore must send
 * exactly that string and map offsets back through the recorded node ranges.
 */

const CFG = window.TCA_CONFIG;

let TCA_STATE = {
  indexed: null, // { text, nodes: [{node, start, end}] }
  lastResult: null,
  highlighted: false,
};

// ---------------------------------------------------------------------------
// 1. Build a text index over the document body's visible text nodes
// ---------------------------------------------------------------------------

/**
 * Returns true when the current page is a PDF rendered by the browser's
 * built-in viewer (Chrome PDF viewer, Firefox, Edge, etc.).
 * In that case document.body has no real text nodes; we fall back to
 * document.body.innerText or the <embed>/<object> path.
 */
function isPDFPage() {
  if (document.contentType === "application/pdf") return true;
  const url = location.href.toLowerCase().split("?")[0];
  if (url.endsWith(".pdf")) return true;
  // Chrome PDF viewer wraps content in an <embed type="application/pdf">
  if (document.querySelector('embed[type="application/pdf"]')) return true;
  return false;
}

/**
 * For PDF pages Chrome exposes the raw text through document.body.innerText
 * (at least partially). We build a simplified index where every "node" is a
 * synthetic text entry pointing at document.body so the offset model still
 * works (even though we can't do in-place DOM highlighting inside the viewer).
 */
function buildPDFTextIndex() {
  // Try innerText first (works best in Chrome PDF viewer)
  let text = (document.body && document.body.innerText) || "";

  // Some browsers expose it via a <pre> element inside the PDF viewer
  if (!text.trim()) {
    const pre = document.querySelector("pre");
    if (pre) text = pre.innerText || pre.textContent || "";
  }

  // Last resort: collect all text content from the whole document
  if (!text.trim()) {
    text = document.documentElement.innerText || document.documentElement.textContent || "";
  }

  // Create a single synthetic node entry that covers the full text.
  // We cannot highlight individual positions inside a PDF viewer, so we
  // skip applyHighlights gracefully in that path.
  TCA_STATE.indexed = {
    text,
    nodes: [],       // empty — PDF DOM nodes aren't highlightable
    isPDF: true,
  };
  return TCA_STATE.indexed;
}

function isVisible(node) {
  const el = node.parentElement;
  if (!el) return false;
  const style = window.getComputedStyle(el);
  if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") {
    return false;
  }
  const tag = el.tagName;
  if (tag === "SCRIPT" || tag === "STYLE" || tag === "NOSCRIPT" || tag === "TEXTAREA") {
    return false;
  }
  return true;
}

function buildTextIndex() {
  // PDF pages need a different extraction strategy
  if (isPDFPage()) {
    return buildPDFTextIndex();
  }

  const walker = document.createTreeWalker(
    document.body,
    NodeFilter.SHOW_TEXT,
    {
      acceptNode(node) {
        if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
        if (!isVisible(node)) return NodeFilter.FILTER_REJECT;
        return NodeFilter.FILTER_ACCEPT;
      },
    }
  );

  const nodes = [];
  let text = "";
  let node;
  while ((node = walker.nextNode())) {
    const start = text.length;
    const value = node.nodeValue;
    text += value;
    nodes.push({ node, start, end: text.length });
    // add a separator so adjacent block text doesn't merge into one word
    text += "\n";
  }

  // Fallback: if the TreeWalker found nothing (e.g. shadow DOM, iframes,
  // or unusual rendering), grab innerText as a plain string.
  if (!text.trim() && document.body) {
    text = document.body.innerText || "";
  }

  TCA_STATE.indexed = { text, nodes };
  return TCA_STATE.indexed;
}

// ---------------------------------------------------------------------------
// 2. Decide whether this looks like a Terms/Policy page
// ---------------------------------------------------------------------------
function looksLikeTC(text) {
  const hay = (document.title + " " + text.slice(0, 4000)).toLowerCase();
  return CFG.TC_HINTS.some((h) => hay.includes(h));
}

// ---------------------------------------------------------------------------
// 3. Call the backend
// ---------------------------------------------------------------------------
async function analyzeCurrentPage() {
  const idx = buildTextIndex();
  const text = idx.text;
  if (text.trim().length < CFG.MIN_TEXT_LENGTH) {
    if (idx.isPDF) {
      return {
        status: "empty",
        message:
          "PDF detected, but the browser couldn't extract its text. " +
          "Try opening the PDF in a new tab directly, or copy-paste the text into " +
          "the backend's /api/analyze-text endpoint manually.",
      };
    }
    return { status: "empty", message: "This page doesn't have enough text to analyze." };
  }
  try {
    const resp = await fetch(CFG.BACKEND_URL + CFG.ANALYZE_TEXT_ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, url: location.href }),
    });
    if (!resp.ok) {
      return { status: "error", message: "Backend returned " + resp.status };
    }
    const data = await resp.json();
    TCA_STATE.lastResult = data;
    return data;
  } catch (e) {
    return {
      status: "error",
      message:
        "Could not reach the analyzer backend at " +
        CFG.BACKEND_URL +
        ". Make sure it is running (uvicorn on port 8090).",
    };
  }
}

// ---------------------------------------------------------------------------
// 4. Highlight the returned ranges in the DOM
// ---------------------------------------------------------------------------
function levelClass(h) {
  if (h.risk_level === "HIGH") return "tca-hl tca-hl-risk-high";
  if (h.risk_level === "MEDIUM") return "tca-hl tca-hl-risk-med";
  if (h.level === "HIGH") return "tca-hl tca-hl-high";
  if (h.level === "MEDIUM") return "tca-hl tca-hl-med";
  return "tca-hl tca-hl-low";
}

function clearHighlights() {
  document.querySelectorAll("span.tca-hl").forEach((span) => {
    const parent = span.parentNode;
    if (!parent) return;
    parent.replaceChild(document.createTextNode(span.textContent), span);
    parent.normalize();
  });
  TCA_STATE.highlighted = false;
}

// wrap a single character range [start,end) that lies within ONE text node
function wrapRangeInNode(entry, startInNode, endInNode, cls, title) {
  const node = entry.node;
  if (!node.parentNode) return;
  const range = document.createRange();
  try {
    range.setStart(node, startInNode);
    range.setEnd(node, endInNode);
  } catch (e) {
    return;
  }
  const span = document.createElement("span");
  span.className = cls;
  span.title = title || "";
  try {
    range.surroundContents(span);
  } catch (e) {
    // range spans element boundaries inside this node fragment - skip safely
  }
}

function applyHighlights(result) {
  if (!TCA_STATE.indexed) buildTextIndex();
  // PDF pages: Chrome's built-in PDF viewer doesn't expose editable DOM nodes,
  // so we can't inject <span> highlights. Skip silently — the popup panel and
  // counts still display correctly.
  if (TCA_STATE.indexed.isPDF) return;

  const { nodes } = TCA_STATE.indexed;
  const highlights = (result.highlights || [])
    .slice()
    // apply from the END of the document backwards so earlier offsets stay valid
    .sort((a, b) => b.start - a.start);

  for (const h of highlights) {
    const cls = levelClass(h);
    const title = (h.risk_level && h.risk_level !== "NONE" ? "[" + h.risk_level + " risk] " : "") + h.text;
    // find the node(s) covering [h.start, h.end)
    for (let i = 0; i < nodes.length; i++) {
      const n = nodes[i];
      if (n.end <= h.start || n.start >= h.end) continue;
      const s = Math.max(h.start, n.start) - n.start;
      const e = Math.min(h.end, n.end) - n.start;
      if (e > s) wrapRangeInNode(n, s, e, cls, title);
    }
  }
  TCA_STATE.highlighted = true;
}

// ---------------------------------------------------------------------------
// 5. Floating summary panel
// ---------------------------------------------------------------------------
function buildPanel(result) {
  removePanel();
  const panel = document.createElement("div");
  panel.id = "tca-panel";

  const counts = result.category_counts || {};
  const header = document.createElement("div");
  header.className = "tca-panel-header";
  header.innerHTML =
    '<span class="tca-title">T&amp;C Analyzer</span>' +
    '<span class="tca-close" id="tca-close">&times;</span>';
  panel.appendChild(header);

  const chips = document.createElement("div");
  chips.className = "tca-chips";
  chips.innerHTML =
    chip("Risky", counts.Risky || 0, "risk") +
    chip("Compulsory", counts.Compulsory || 0, "comp") +
    chip("Important", counts.Important || 0, "imp") +
    chip("Normal", counts.Normal || 0, "norm");
  panel.appendChild(chips);

  const body = document.createElement("div");
  body.className = "tca-panel-body";
  const risky = (result.clauses || []).filter(
    (c) => c.category === "Risky" || c.category === "Compulsory"
  );
  if (!risky.length) {
    body.innerHTML = '<p class="tca-empty">No risky or compulsory clauses detected.</p>';
  } else {
    risky.forEach((c) => {
      const item = document.createElement("div");
      item.className = "tca-item tca-item-" + (c.category === "Risky" ? "risk" : "comp");
      item.innerHTML =
        '<div class="tca-item-cat">' + c.category + "</div>" +
        '<div class="tca-item-sum">' + escapeHtml(c.summary || c.clause_text.slice(0, 120)) + "</div>";
      body.appendChild(item);
    });
  }
  panel.appendChild(body);

  document.body.appendChild(panel);
  document.getElementById("tca-close").addEventListener("click", () => {
    removePanel();
    clearHighlights();
  });
}

function chip(label, n, kind) {
  return (
    '<span class="tca-chip tca-chip-' + kind + '">' +
    '<b>' + n + "</b> " + label +
    "</span>"
  );
}

function removePanel() {
  const p = document.getElementById("tca-panel");
  if (p) p.remove();
}

function escapeHtml(s) {
  return (s || "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );
}

// ---------------------------------------------------------------------------
// 6. Orchestration + messaging with the popup
// ---------------------------------------------------------------------------
async function runAnalysis() {
  clearHighlights();
  removePanel();
  const result = await analyzeCurrentPage();
  if (result.status === "analyzed") {
    // Tag whether this was a PDF so the popup can adjust its message
    result.is_pdf = !!(TCA_STATE.indexed && TCA_STATE.indexed.isPDF);
    applyHighlights(result);
    buildPanel(result);
  }
  return result;
}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg && msg.type === "TCA_ANALYZE") {
    runAnalysis().then((r) => sendResponse(r));
    return true; // async response
  }
  if (msg && msg.type === "TCA_CLEAR") {
    clearHighlights();
    removePanel();
    sendResponse({ ok: true });
    return false;
  }
  if (msg && msg.type === "TCA_DETECT") {
    buildTextIndex();
    const text = TCA_STATE.indexed.text;
    sendResponse({
      isTC: looksLikeTC(text),
      length: text.trim().length,
    });
    return false;
  }
  return false;
});
