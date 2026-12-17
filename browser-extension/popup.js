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
    const el = $("detect");
    el.innerHTML =
      '<span class="badge badge-pdf">' +
      "⚠️ PDF page — inline highlights won't work. " +
      'Use the <a href="' + CFG.BACKEND_URL + '" target="_blank">backend upload</a> ' +
      "or click Analyze to see clause counts." +
      "</span>";
    // Analysis can still work if Chrome exposes text; don't block the button.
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
  const tabId = tab.id;

  btn.disabled = true;
  setStatus("Analyzing this page...", false);
  $("counts").hidden = true;
  $("summary-list").innerHTML = "";

  const result = await sendToTab(tabId, { type: "TCA_ANALYZE" });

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
      (result.is_pdf
        ? "Results shown below (PDF pages cannot be highlighted inline)."
        : "Highlights added to the page."),
    false
  );

  renderSummaries(result.clauses || []);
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
