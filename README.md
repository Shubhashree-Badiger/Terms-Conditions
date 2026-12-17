# AI-Based Intelligent Education Policy & T&C Analyzer

Analyzes educational institution policy / regulation / T&C PDFs **clause by clause**
and helps students understand the important parts without reading the whole document.

For every clause the system:
1. Identifies the most important words and phrases (conditions, thresholds, consequences)
2. Assigns an importance score and level — HIGH / MEDIUM / LOW
3. Locates those phrases in the original PDF (pixel-accurate coordinates)
4. Highlights them in an annotated copy of the PDF
5. Generates a one-line plain-English summary
6. Returns structured JSON via REST API

**Two ways to use it:**
- **Web app** — upload a PDF, view highlighted clauses + summaries, download an annotated PDF.
- **Browser extension** — analyze Terms & Conditions **live on any web page** in
  real time, classifying each clause as **Risky / Compulsory / Important / Normal**
  and highlighting it inline (see `browser-extension/`).

Plus two QA tools: an **accuracy calculator** (`scripts/accuracy_report.py`) and a
**highlight inspector** (`scripts/inspect_highlights.py`).

---

## Tech Stack

| Layer | Technology |
|-------|------------|
| Language | Python 3.13 |
| PDF processing | PyMuPDF (fitz) |
| NLP — keywords | YAKE |
| NLP — semantics | Sentence-Transformers (all-MiniLM-L6-v2) |
| NLP — parsing | spaCy (en_core_web_sm) |
| Summarization | Hugging Face Transformers · T5-small |
| Backend API | FastAPI + Uvicorn |
| Database | SQLite + SQLAlchemy |
| Frontend | React + Vite + PDF.js |
| Testing | pytest · httpx |

---

## Project Structure

```
tc-analyzer/
├── backend/            FastAPI app
│   ├── app/            config, main, models, routes, services, utils
│   ├── tests/          104 pytest tests
│   ├── uploads/        uploaded PDFs (runtime)
│   ├── outputs/        cached result JSONs (runtime)
│   └── requirements.txt
├── ml/                 NLP pipeline modules
│   ├── preprocessing/  pdf_extractor, text_preprocessor, emphasis_extractor
│   ├── clause_segmentation/
│   ├── importance/     phrase_extractor, constraint_extractor, importance_scorer, risk_scorer
│   ├── coordinate_mapping/
│   ├── annotation/
│   ├── summarization/
│   ├── analysis_pipeline.py   PDF pipeline
│   └── text_pipeline.py       real-time TEXT pipeline (browser extension)
├── frontend/           React + Vite SPA
│   └── src/            App.jsx, api.js, components/
├── browser-extension/  Chrome/Edge MV3 extension (real-time T&C analysis)
├── configs/            education_lexicon.json, risk_lexicon.json, model_config.json
├── data/               raw/ PDFs, annotations/ (answer keys), metadata/ (reports)
├── outputs/            annotated_pdfs/ (runtime)
├── scripts/            batch_analyze, run_evaluation, error_analysis,
│                       accuracy_report (accuracy %), inspect_highlights (QA tool)
├── evaluation/         phrase_metrics, summary_metrics, mapping_metrics
├── verify_setup.py
└── README.md
```

---

## One-Time Setup (run once after cloning)

> **Prerequisite:** Python 3.11+ and Node.js 18+ must be installed.

Open a terminal in the `tc-analyzer` folder and run:

```powershell
# 1. Create and populate the Python virtual environment
python -m venv venv
venv\Scripts\python.exe -m pip install --upgrade pip
venv\Scripts\python.exe -m pip install -r backend\requirements.txt

# 2. Download the spaCy language model
venv\Scripts\python.exe -m spacy download en_core_web_sm

# 3. Install frontend dependencies
cd frontend
npm install
cd ..

# 4. Verify everything installed correctly (optional but recommended)
venv\Scripts\python.exe verify_setup.py
```

The first `Analyze` click also downloads two ML models (~100 MB total) automatically:
- `all-MiniLM-L6-v2` — sentence embeddings (SBERT)
- `t5-small` — summarization

They are cached in `~/.cache/huggingface` after the first download.

---

## Running the App

Open **two separate terminals** in the `tc-analyzer` folder.

### Terminal 1 — Backend API (port 8090)

```powershell
cd backend
..\venv\Scripts\python.exe -m uvicorn app.main:app --port 8090
```

You should see:
```
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8090
```

### Terminal 2 — Frontend (port 5173)

```powershell
cd frontend
npm run dev
```

You should see:
```
VITE ready in ...ms
➜  Local:   http://localhost:5173/
```

### Open the app

```
http://localhost:5173
```

- **API docs (Swagger):** http://localhost:8090/docs
- **Health check:** http://localhost:8090/api/health

> **Note:** Port 8000 is blocked on some Windows machines (winerror 10013).
> This project uses **8090**. If you change it, also update `frontend/vite.config.js`.

---

## How to Use

1. Open **http://localhost:5173** in your browser
2. Click the upload area (or drag-and-drop) to select an educational policy PDF
3. Click **Analyze document**
4. Watch the real-time progress bar (6 stages)
5. When done, switch between **List view** and **PDF view**:
   - **List view** — searchable, filterable clause cards with summaries and highlighted phrases
   - **PDF view** — the original PDF with color-coded highlight overlays; hover for summary, click for details
6. Click **Download annotated PDF** to get the standalone highlighted PDF

---

## API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET  | `/api/health` | Health check |
| POST | `/api/upload` | Upload a PDF (multipart/form-data), returns `document_id` |
| POST | `/api/analyze-text` | Analyze RAW TEXT (browser extension / real-time). Body `{text, url}`. Returns clauses with 4-way category, phrases with character offsets, and summaries |
| POST | `/api/analyze/{id}` | Run analysis (synchronous), returns full result JSON |
| POST | `/api/analyze-async/{id}` | Start analysis in background, poll for progress |
| GET  | `/api/documents/{id}/progress` | Live stage number (0-6) for polling |
| GET  | `/api/documents/{id}` | Metadata / status |
| GET  | `/api/documents/{id}/results` | Full analysis JSON |
| GET  | `/api/documents/{id}/clauses` | Clauses array only |
| GET  | `/api/documents/{id}/original` | Original (unmodified) PDF |
| GET  | `/api/documents/{id}/annotated` | Annotated (highlighted) PDF |

Append `?force=true` to either analyze endpoint to bypass cached results.

---

## Running Tests

```powershell
cd backend
..\venv\Scripts\python.exe -m pytest tests -q
```

Expected: **104 tests passing**.

---

## Browser Extension (real-time T&C analysis)

A Chrome/Edge Manifest-V3 extension that analyzes Terms & Conditions and privacy
policies **live on any web page** — no download/upload needed. It highlights
risky / compulsory / important clauses inline and shows one-line summaries.

```
1. Start the backend (uvicorn on port 8090 — see "Running the App").
2. Open chrome://extensions  (or edge://extensions)
3. Enable "Developer mode"
4. Click "Load unpacked" and select the  browser-extension  folder
5. Open any T&C page, click the T&C Analyzer icon, click "Analyze this page"
```

Full details and screenshots of behavior: see `browser-extension/README.md`.
The extension calls the backend's `POST /api/analyze-text` endpoint.

---

## Accuracy Calculator & Highlight Inspector

Two command-line tools to measure and verify how well the system works.

### 1. Accuracy calculator — how accurate is the project?

Runs the pipeline on every labelled document in `data/annotations/` and reports
Precision / Recall / F1 for important-word detection, ROUGE for summaries,
coordinate-mapping success rate, and a single **overall accuracy %**.

```powershell
venv\Scripts\python.exe scripts\accuracy_report.py
# or a single document / PDF:
venv\Scripts\python.exe scripts\accuracy_report.py --doc EDU_DOC_EVAL --pdf "data\raw\Some.pdf"
```

Report is saved to `data/metadata/accuracy_report.json`. To create/extend the
answer key, run `scripts\run_evaluation.py --seed`, then verify the generated
`data/annotations/<id>.json` by hand.

### 2. Highlight inspector — WHAT does it highlight, and why?

Prints, per clause, every highlighted phrase with its score, level, the reason
it was chosen (threshold / condition / consequence / emphasis / centrality /
domain), its risk, and whether it was located. Optionally writes a color-coded
HTML report.

```powershell
# inspect a PDF (add --max 15 to limit clauses; full docs can take a minute)
venv\Scripts\python.exe scripts\inspect_highlights.py "data\raw\Some.pdf" --html report.html

# inspect raw text (uses the real-time text pipeline)
venv\Scripts\python.exe scripts\inspect_highlights.py --text notes.txt
```

---

## Other Batch / Evaluation Tools (optional)

```powershell
# Analyze every PDF in data/raw/ and write a batch summary
venv\Scripts\python.exe scripts\batch_analyze.py

# Phrase P/R/F1 + ROUGE against a ground-truth answer key (seeds a template)
venv\Scripts\python.exe scripts\run_evaluation.py

# Generate a structured error analysis report
venv\Scripts\python.exe scripts\error_analysis.py
```

---

## Stopping the Servers

Press **Ctrl+C** in each terminal.

---

## System Design Principles

- The original PDF is never modified — annotation always writes to a separate copy.
- ML models (SBERT, T5) are loaded once at startup, not per clause.
- If one clause fails, the pipeline logs it and continues with the rest.
- Phrase selection is driven by **clause centrality** (how much the phrase captures
  what the clause is about), **constraint detection** (numbers, thresholds, conditions,
  consequences), **domain lexicon**, and **original document emphasis** (bold/italic).
- No hosted LLMs, no internet required after the one-time model download.

---

## Disclaimer

This tool analyzes educational policies to aid understanding.
It does **not** provide legal advice or determine whether a policy is legally valid.
