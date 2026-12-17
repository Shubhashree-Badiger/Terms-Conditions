import React, { useState, useRef, useEffect, useCallback } from "react";
import { health, uploadPdf, analyzeAsync, getProgress, getResults } from "./api";
import ProgressSteps from "./components/ProgressSteps.jsx";
import ResultsPanel from "./components/ResultsPanel.jsx";
import HistoryPanel from "./components/HistoryPanel.jsx";

// ── Dark mode: persisted in localStorage ────────────────────────
function useDarkMode() {
  const [dark, setDark] = useState(() => localStorage.getItem("tcDark") === "1");
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    localStorage.setItem("tcDark", dark ? "1" : "0");
  }, [dark]);
  return [dark, setDark];
}

// ── History: last 7 results persisted in localStorage ───────────
const HISTORY_KEY = "tcHistory";
function loadHistory() {
  try { return JSON.parse(localStorage.getItem(HISTORY_KEY) || "[]"); }
  catch { return []; }
}
function saveHistory(item, prev) {
  const next = [item, ...prev.filter((h) => h.document_id !== item.document_id)].slice(0, 7);
  localStorage.setItem(HISTORY_KEY, JSON.stringify(next));
  return next;
}

export default function App() {
  const [file, setFile]       = useState(null);
  const [dragOver, setDragOver] = useState(false);
  const [stage, setStage]     = useState(-1);
  const [busy, setBusy]       = useState(false);
  const [error, setError]     = useState("");
  const [result, setResult]   = useState(null);
  const [backendOk, setBackendOk] = useState(null);
  const [dark, setDark]       = useDarkMode();
  const [history, setHistory] = useState(loadHistory);
  const fileInput = useRef(null);

  useEffect(() => {
    health().then(() => setBackendOk(true)).catch(() => setBackendOk(false));
  }, []);

  function pickFile(e) {
    const f = e.target.files?.[0];
    if (f) { setFile(f); setResult(null); setError(""); setStage(-1); }
  }

  function onDrop(e) {
    e.preventDefault();
    setDragOver(false);
    const f = e.dataTransfer.files?.[0];
    if (f && f.type === "application/pdf") {
      setFile(f); setResult(null); setError(""); setStage(-1);
    }
  }

  async function run() {
    if (!file) return;
    setBusy(true); setError(""); setResult(null);
    try {
      setStage(0);
      const up = await uploadPdf(file);
      await analyzeAsync(up.document_id);
      const finalProgress = await pollUntilDone(up.document_id);
      if (finalProgress.error) throw new Error(finalProgress.message || "Analysis failed");
      const res = await fetchResultsWithRetry(up.document_id, 6);

      // persist to history
      const histItem = {
        document_id: res.document_id,
        filename: file.name,
        date: new Date().toLocaleDateString(),
        total_clauses: res.total_clauses,
        high: (res.clauses || []).filter((c) =>
          (c.important_phrases || []).some((p) => (p.level || "").toUpperCase() === "HIGH")
        ).length,
        medium: (res.clauses || []).filter((c) =>
          (c.important_phrases || []).some((p) => (p.level || "").toUpperCase() === "MEDIUM")
        ).length,
      };
      setHistory((prev) => saveHistory(histItem, prev));

      setStage(res.status === "scanned" ? -1 : 6);
      setResult(res);
    } catch (err) {
      setError(err.message || "Something went wrong");
      setStage(-1);
    } finally {
      setBusy(false);
    }
  }

  async function fetchResultsWithRetry(documentId, attempts = 6) {
    let lastErr;
    for (let i = 0; i < attempts; i++) {
      try { return await getResults(documentId); }
      catch (e) { lastErr = e; await new Promise((r) => setTimeout(r, 800)); }
    }
    throw lastErr || new Error("Results not found");
  }

  function pollUntilDone(documentId) {
    return new Promise((resolve, reject) => {
      let misses = 0;
      const tick = async () => {
        try {
          const p = await getProgress(documentId);
          misses = 0;
          if (p.stage >= 0) setStage(p.stage);
          if (p.done)  return resolve(p);
          if (p.error) return resolve(p);
          setTimeout(tick, 700);
        } catch (e) {
          misses += 1;
          if (misses > 8) return reject(e);
          setTimeout(tick, 700);
        }
      };
      tick();
    });
  }

  function handleHistorySelect(item) {
    // re-fetch results for a previous document
    setError(""); setStage(-1); setResult(null);
    getResults(item.document_id)
      .then((res) => { setResult(res); setStage(6); })
      .catch(() => setError(`Could not reload "${item.filename}". Re-upload to analyze again.`));
  }

  return (
    <div className="app">
      {/* ── HERO ─────────────────────────────────────────────── */}
      <header className="hero">
        <div className="hero-inner">
          <div className="hero-left">
            <div className="hero-logo">
              <div className="hero-logo-icon">📋</div>
              <span className="hero-logo-text">T&amp;C Analyzer</span>
            </div>
            <h1>AI-Based Education Policy<br />&amp; T&amp;C Analyzer</h1>
            <p className="hero-sub">
              Upload any institutional PDF — admission rules, hostel agreements,
              examination regulations — and instantly see every risky clause
              highlighted with a plain-English summary.
            </p>
            <div className="hero-badges">
              <span className="hero-badge">🔒 Runs 100% locally</span>
              <span className="hero-badge">⚡ No data sent to cloud</span>
              <span className="hero-badge">🎓 Education-domain NLP</span>
              <span className="hero-badge">🔍 Risk-aware highlighting</span>
            </div>
          </div>
          <div className="hero-right">
            <button className="dark-toggle" onClick={() => setDark((d) => !d)}>
              {dark ? "☀️ Light mode" : "🌙 Dark mode"}
            </button>
            <div className="backend-pill">
              <span className={`backend-dot ${
                backendOk === null ? "backend-dot-loading" :
                backendOk ? "backend-dot-ok" : "backend-dot-err"
              }`} />
              {backendOk === null ? "Connecting…" : backendOk ? "Backend online" : "Backend offline"}
            </div>
          </div>
        </div>
      </header>

      <main className="app-body">
        {/* ── BACKEND OFFLINE WARNING ──────────────────────── */}
        {backendOk === false && (
          <div className="banner banner-warn">
            ⚠️ Backend not reachable. Start it with:{" "}
            <code>uvicorn app.main:app --port 8090</code> (from the backend folder).
          </div>
        )}

        {/* ── HISTORY ──────────────────────────────────────── */}
        {history.length > 0 && !result && (
          <HistoryPanel
            history={history}
            onSelect={handleHistorySelect}
            onClear={() => { localStorage.removeItem(HISTORY_KEY); setHistory([]); }}
          />
        )}

        {/* ── UPLOAD SECTION ───────────────────────────────── */}
        <div className="upload-section">
          <h2>📂 Upload your document</h2>

          <div
            className={`uploader ${dragOver ? "drag-over" : ""} ${file ? "has-file" : ""}`}
            onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
            onDragLeave={() => setDragOver(false)}
            onDrop={onDrop}
            onClick={() => fileInput.current?.click()}
          >
            <input
              ref={fileInput}
              type="file"
              accept="application/pdf"
              onChange={pickFile}
              hidden
            />
            <div className="upload-icon-wrap">
              <span className="upload-icon">{file ? "✅" : "📄"}</span>
            </div>
            <div className="upload-title">
              {file ? file.name : "Drop a PDF here, or click to browse"}
            </div>
            <div className="upload-hint">
              {file
                ? `${(file.size / 1024).toFixed(0)} KB · PDF`
                : "Supports institutional policy PDFs up to 50 MB"}
            </div>
            {busy && <div className="upload-progress-bar" style={{ width: `${Math.min((stage / 6) * 100, 95)}%` }} />}
          </div>

          <div className="actions">
            <button
              className="btn btn-primary"
              disabled={!file || busy}
              onClick={run}
            >
              {busy ? "⏳ Analyzing…" : "🔍 Analyze document"}
            </button>
            {file && !busy && (
              <button
                className="btn btn-ghost"
                onClick={() => { setFile(null); setResult(null); setStage(-1); setError(""); }}
              >
                ✕ Clear
              </button>
            )}
          </div>
        </div>

        {/* ── ERROR ────────────────────────────────────────── */}
        {error && <div className="banner banner-error">❌ {error}</div>}

        {/* ── LOADING SCREEN ───────────────────────────────── */}
        {busy && <AnalysisLoader stage={stage} />}

        {/* ── RESULTS ──────────────────────────────────────── */}
        {!busy && <ResultsPanel result={result} />}
      </main>

      <footer className="footer">
        T&amp;C Analyzer · Built with FastAPI + React · Runs fully on-device ·{" "}
        <a href="https://github.com/Shubhashree-Badiger/Terms-Conditions" target="_blank" rel="noreferrer">
          GitHub
        </a>
        <br />This tool aids understanding of educational policies. It does not provide legal advice.
      </footer>
    </div>
  );
}

// ── Analysis loader component ────────────────────────────────────
const STEPS = [
  { icon: "⬆️", label: "Uploading PDF" },
  { icon: "📖", label: "Extracting text & coordinates" },
  { icon: "✂️", label: "Detecting clauses" },
  { icon: "🔎", label: "Finding important phrases" },
  { icon: "📍", label: "Mapping highlights to PDF" },
  { icon: "✍️", label: "Generating summaries" },
  { icon: "✅", label: "Analysis complete" },
];

function AnalysisLoader({ stage }) {
  const pct = Math.round(((stage + 1) / STEPS.length) * 100);
  const currentStep = STEPS[stage] || STEPS[0];
  return (
    <div className="loading-screen">
      <div className="loading-header">
        <div className="loading-spinner" />
        <div>
          <div className="loading-title">Analyzing your document…</div>
          <div className="loading-sub">
            {currentStep.icon} {currentStep.label}
          </div>
        </div>
      </div>
      <ol className="loading-steps">
        {STEPS.map((s, i) => {
          const state = i < stage ? "done" : i === stage ? "active" : "todo";
          return (
            <li key={s.label} className={`loading-step loading-step-${state}`}>
              <span className="loading-step-icon">
                {state === "done" ? "✓" : state === "active" ? "⟳" : i + 1}
              </span>
              <span>{s.icon} {s.label}</span>
            </li>
          );
        })}
      </ol>
      <div className="loading-bar-wrap">
        <div className="loading-bar-fill" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}
