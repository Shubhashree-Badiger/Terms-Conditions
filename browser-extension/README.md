# T&C Analyzer - Browser Extension

Real-time analysis of **Terms & Conditions** and **privacy policies** on any web
page. This is **Objective 3** from the project PPT: a browser plug-in that
instantly analyzes T&C and highlights risky / compulsory / important clauses
while the user is on the page — no need to download the document and upload it.

## What it does

1. Scrapes the visible text of the current page.
2. Sends it to the analyzer backend (`POST /api/analyze-text`).
3. Highlights clause phrases **inline** on the page, colored by risk:
   - red = high-risk, orange = medium / compulsory, yellow = important
4. Shows a floating panel + popup with the 4-way clause breakdown
   (**Risky / Compulsory / Important / Normal**) and one-line summaries.

## Prerequisite

The backend must be running (it provides the NLP):

```powershell
cd ../backend
..\venv\Scripts\python.exe -m uvicorn app.main:app --port 8090
```

The extension talks to `http://localhost:8090` by default. To change it, edit
`config.js` → `BACKEND_URL`.

## Install (Chrome / Edge / Brave)

1. Open `chrome://extensions` (or `edge://extensions`).
2. Turn on **Developer mode** (top-right).
3. Click **Load unpacked**.
4. Select this `browser-extension` folder.
5. Pin the **T&C Analyzer** icon to the toolbar.

## Use

1. Open any Terms & Conditions / privacy policy page (or any page with text).
2. Click the **T&C Analyzer** toolbar icon.
   - The green dot = backend online.
   - A badge tells you if the page looks like a T&C document.
3. Click **Analyze this page**.
4. Risky/important phrases get highlighted inline; the popup lists the risky
   and compulsory clauses with summaries.
5. **Clear highlights** removes them.

## Files

| File | Purpose |
|------|---------|
| `manifest.json` | MV3 extension manifest |
| `config.js` | backend URL + detection settings |
| `content.js` | scrapes text, highlights ranges, floating panel |
| `content.css` | inline highlight + panel styles |
| `popup.html/.css/.js` | toolbar popup UI |
| `background.js` | service worker |
| `icons/` | toolbar icons |

## Notes

- The backend uses `allow_origins=["*"]`, so the extension can call it from any
  page during development.
- Highlight positions are computed from character offsets returned by the
  backend and mapped back onto the page's text nodes.
