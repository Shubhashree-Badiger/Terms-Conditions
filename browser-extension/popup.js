/* global chrome */
/*
 * Popup controller for the T&C Analyzer extension.
 * Talks to the active tab's content script via chrome.tabs.sendMessage.
 */
const CFG = window.TCA_CONFIG;

const $ = (id) => document.getElementById(id);

document.addEventListener("DOMContentLoaded", () => {
  $("backend-url").textContent = CFG.BACKEND_URL;
  checkBackend();
  detectPage();

  $("analyze").addEventListener("click", onAnalyze);
  $("clear").addEventListener("click", onClear);
});

async function activeTabId() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab ? tab.id : null;
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab || null;
}

function sendToTab(tabId, message) {
  return new Promise((resolve) => {
    chrome.tabs.sendMessage(tabId, message, (resp) => {
      if (chrome.runtime.lastError) {
        resolve({ status: "error", message: chrome.runtime.lastError.message });
      } else {
        resolve(resp || { status: "error", message: "No response" });
      }
    });
  });
}

async function checkBackend() {
  try {
    const r = await fetch(CFG.BACKEND_URL + CFG.HEALTH_ENDPOINT);
    const dot = $("backend-dot");
    if (r.ok) {
      dot.className = "dot dot-ok";
      dot.title = "backend online";
    } else {
      dot.className = "dot dot-bad";
      dot.title = "backend error " + r.status;
    }
  } catch (e) {
    $("backend-dot").className = "dot dot-bad";
    $("backend-dot").title = "backend offline";
  }
}

async function detectPage() {
  const tab = await activeTab();
  if (!tab) return;

  // --- PDF detection: show a banner before the user even clicks Analyze ---
  const url = (tab.url || "").toLowerCase().split("?")[0];
  if (url.endsWith(".pdf")) {
    const isLocal = url.startsWith("file://");
    const el = $("detect");
    el.innerHTML =
      '<span class="badge badge-pdf">' +
      "📄 PDF detected — " +
      (isLocal
        ? "local file. Inline highlights not available; clause counts will show below."
        : "will be sent to backend for full analysis. Inline highlights not available.") +
      "</span>";
    return;
  }

  const resp = await sendToTab(tab.id, { type: "TCA_DETECT" });
  const el = $("detect");
  if (resp && resp.length != null) {
    if (resp.isTC) {
      el.innerHTML = '<span class="badge badge-tc">Looks like a Terms / Policy page</span>';
    } else {
      el.innerHTML = '<span class="badge badge-maybe">General page &middot; analysis still works</span>';
    }
  }
}

async function onAnalyze() {
  const btn = $("analyze");
  const tab = await activeTab();
  if (!tab) return;

  btn.disabled = true;
  setStatus("Analyzing this page...", false);
  $("counts").hidden = true;
  $("summary-list").innerHTML = "";

  const url = (tab.url || "").toLowerCase().split("?")[0];
  const isPDF = url.endsWith(".pdf");

  let result;
  if (isPDF) {
    result = await analyzePDF(tab.url);
  } else {
    result = await sendToTab(tab.id, { type: "TCA_ANALYZE" });
  }

  btn.disabled = false;

  if (!result || result.status === "error") {
    setStatus((result && result.message) || "Analysis failed.", true);
    return;
  }
  if (result.status === "empty") {
    setStatus(result.message || "Not enough text on this page.", false);
    return;
  }

  const counts = result.category_counts || {};
  $("c-risk").textContent = counts.Risky || 0;
  $("c-comp").textContent = counts.Compulsory || 0;
  $("c-imp").textContent = counts.Important || 0;
  $("c-norm").textContent = counts.Normal || 0;
  $("counts").hidden = false;

  setStatus(
    "Analyzed " + result.total_clauses + " clauses in " +
      (result.processing_seconds || "?") + "s. " +
      (isPDF
        ? "Results shown below (inline highlights not available for PDFs)."
        : "Highlights added to the page."),
    false
  );

  renderSummaries(result.clauses || []);
}

/**
 * PDF analysis path — runs entirely in the popup (no content script needed).
 *
 * Steps:
 *   1. Fetch the PDF bytes from the tab's URL.
 *   2. POST them to /api/upload  → get document_id.
 *   3. POST to /api/analyze/{document_id} → get clause results.
 *
 * Normalizes the PDF pipeline's clause format to match the text pipeline's
 * shape (adds per-clause `category` and top-level `category_counts`).
 */
async function analyzePDF(pdfUrl) {
  // --- Step 1: fetch the PDF ---
  setStatus("Fetching PDF…", false);
  let pdfBlob;
  try {
    const r = await fetch(pdfUrl);
    if (!r.ok) throw new Error("HTTP " + r.status);
    pdfBlob = await r.blob();
  } catch (e) {
    // Local file:// PDFs can't be fetched by extensions without extra permissions.
    // Fall back to a clear message.
    return {
      status: "error",
      message:
        "Could not fetch the PDF (" + e.message + "). " +
        "For local files, open it via a web server or use the backend upload page.",
    };
  }

  // --- Step 2: upload ---
  setStatus("Uploading PDF to backend…", false);
  const filename = pdfUrl.split("/").pop().split("?")[0] || "document.pdf";
  const form = new FormData();
  form.append("file", pdfBlob, filename);

  let uploadData;
  try {
    const r = await fetch(CFG.BACKEND_URL + "/api/upload", {
      method: "POST",
      body: form,
    });
    if (!r.ok) {
      const err = await r.json().catch(() => ({}));
      return { status: "error", message: "Upload failed: " + (err.detail || r.status) };
    }
    uploadData = await r.json();
  } catch (e) {
    return {
      status: "error",
      message: "Could not reach the backend at " + CFG.BACKEND_URL + ". Is it running?",
    };
  }

  const docId = uploadData.document_id;

  // --- Step 3: analyze (async with polling so the popup stays responsive) ---
  setStatus("Queuing analysis of " + uploadData.total_pages + "-page PDF…", false);
  try {
    const startR = await fetch(CFG.BACKEND_URL + "/api/analyze-async/" + docId, {
      method: "POST",
    });
    if (!startR.ok) {
      const err = await startR.json().catch(() => ({}));
      return { status: "error", message: "Analysis failed: " + (err.detail || startR.status) };
    }
  } catch (e) {
    return { status: "error", message: "Analysis request failed: " + e.message };
  }

  // Poll progress until done (stage 6) or error (stage -1)
  let result = null;
  const POLL_INTERVAL = 1500; // ms
  const MAX_POLLS = 120;      // 3 minutes max
  for (let i = 0; i < MAX_POLLS; i++) {
    await new Promise((r) => setTimeout(r, POLL_INTERVAL));
    try {
      const progR = await fetch(
        CFG.BACKEND_URL + "/api/documents/" + docId + "/progress"
      );
      if (!progR.ok) continue;
      const prog = await progR.json();
      setStatus(
        "Analyzing PDF… stage " + prog.stage + "/6" +
          (prog.label ? " — " + prog.label : ""),
        false
      );
      if (prog.done || prog.stage === 6) {
        // Fetch the full result
        const resR = await fetch(
          CFG.BACKEND_URL + "/api/documents/" + docId + "/results"
        );
        if (!resR.ok) {
          return { status: "error", message: "Could not fetch analysis results." };
        }
        result = await resR.json();
        break;
      }
      if (prog.error || prog.stage === -1) {
        return {
          status: "error",
          message: "Analysis failed on the backend: " + (prog.label || "unknown error"),
        };
      }
    } catch (e) {
      // transient network hiccup — keep polling
    }
  }

  if (!result) {
    return {
      status: "error",
      message: "Analysis timed out. The PDF may be too large. Try the backend upload page.",
    };
  }

  // --- Normalize PDF pipeline result to match text-pipeline shape ---
  // The PDF pipeline puts risk info in important_phrases[].risk_level;
  // the popup expects clause.category and top-level category_counts.
  if (result.status === "analyzed" && !result.category_counts) {
    const counts = { Risky: 0, Compulsory: 0, Important: 0, Normal: 0 };
    (result.clauses || []).forEach((c) => {
      if (!c.category) {
        // Derive category from the highest-risk phrase in the clause
        const phrases = c.important_phrases || [];
        const hasHigh = phrases.some((p) => p.risk_level === "HIGH" || p.level === "HIGH");
        const hasMed  = phrases.some((p) => p.risk_level === "MEDIUM" || p.level === "MEDIUM");
        const hasCons = phrases.some((p) =>
          (p.constraint_type || "").toLowerCase().includes("compulsory") ||
          (p.constraint_type || "").toLowerCase().includes("mandatory") ||
          (p.category || "").toLowerCase().includes("compulsory")
        );
        if (hasHigh)       c.category = "Risky";
        else if (hasCons)  c.category = "Compulsory";
        else if (hasMed)   c.category = "Important";
        else               c.category = "Normal";
      }
      counts[c.category] = (counts[c.category] || 0) + 1;
    });
    result.category_counts = counts;
  }

  return result;
}

function renderSummaries(clauses) {
  const list = $("summary-list");
  list.innerHTML = "";
  const important = clauses.filter(
    (c) => c.category === "Risky" || c.category === "Compulsory"
  );
  if (!important.length) {
    list.innerHTML = '<p class="status">No risky or compulsory clauses found.</p>';
    return;
  }
  important.forEach((c) => {
    const div = document.createElement("div");
    div.className = "sum-item " + (c.category === "Risky" ? "risk" : "comp");
    div.innerHTML =
      '<div class="sum-cat">' + c.category + "</div>" +
      '<div class="sum-text">' + escapeHtml(c.summary || c.clause_text.slice(0, 140)) + "</div>";
    list.appendChild(div);
  });
}

async function onClear() {
  const tab = await activeTab();
  if (!tab) return;
  await sendToTab(tab.id, { type: "TCA_CLEAR" });
  $("counts").hidden = true;
  $("summary-list").innerHTML = "";
  setStatus("Highlights cleared.", false);
}

function setStatus(msg, isErr) {
  const el = $("status");
  el.textContent = msg;
  el.className = "status" + (isErr ? " err" : "");
}

function escapeHtml(s) {
  return (s || "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])
  );
}
