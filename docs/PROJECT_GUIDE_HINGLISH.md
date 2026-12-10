# IntelliCheck – Poora Project A se Z tak (Hinglish Guide)

> Ye doc us banday ke liye hai jo tech samajhta hai, par is project ko pehli baar dekh raha hai.
> Iske saath styled PDF version bhi repo mein hai: [IntelliCheck_Complete_Hinglish_Guide.pdf](IntelliCheck_Complete_Hinglish_Guide.pdf).

---

## 1. Ye project hai kya? (One-line)

**IntelliCheck ek full-stack academic integrity aur document intelligence web app hai** jo PDF, DOCX aur TXT documents ko check karta hai — kitna copy hai, online kis source se match hua (Source DNA + Risk Highlights), AI-written linguistic patterns kaise hain, citations/references match karte hain ya nahi, writing clarity kaise improve karein, versions ke beech kya change hua, kaunse research papers cite kar sakte ho, aur SHA-256 + QR se document asli hai ya tamper hua.

**GitHub repo:** https://github.com/Emomohit/IntelliCheck  
**Automated test suite:** `44` tests (`python manage.py test analyzer`)

---

## 2. Tech stack – kya-kya use hua aur kyun

| Cheez | Kaam | Simple analogy |
|---|---|---|
| **Python 3.12** | Poora backend isi me | Project ki bhasha |
| **Django 6** | Web framework – URLs, pages, database, forms, CSRF, HMAC signing | Restaurant ka manager |
| **FastAPI + Uvicorn** | Local 2-document comparison microservice (`/compare`); Vercel par in-process fallback | Alag specialized chef |
| **Pure-Python TF-IDF** | Lightweight TF-IDF + cosine similarity engine (`analyzer/similarity.py`) bina heavy NumPy/SciPy ke | Smart word-weight calculator |
| **SQLite** | Local DB (`db.sqlite3`); Vercel par `/tmp/intellicheck_db.sqlite3` | Notebook / register |
| **HTML + CSS + Bootstrap 5 + Chart.js** | Dark glassmorphism UI, sidebar, drag-drop upload, charts | Interior & live dashboard |
| **PyMuPDF, python-docx** | PDF / DOCX se text nikalna | File kholne wala tool |
| **Google Gemini SDK (`google-genai`)** | Internet match classification, AI pattern detection, 3-version academic rewriting | Smart reading assistant |
| **difflib** (Python built-in) | Do text versions ke beech sentence & word-level diff | Spot-the-difference solver |
| **hashlib (SHA-256) + qrcode** | File fingerprint + SVG QR code generation | Tamper-evident digital seal |
| **OpenAlex / Crossref API** | Free academic research papers (no API key needed) | Online library catalog |
| **ReportLab** | Downloadable PDF reports + documentation guide PDF | Report printer |
| **Vercel + GitHub** | Code hosting & automatic deployment | Live shop address |

---

## 3. Project ka folder structure

```text
IntelliCheck/
├── manage.py                     → Django CLI (runserver, migrate, test)
├── requirements.txt              → Local Python dependencies
├── pyproject.toml                → Vercel runtime & dependencies list (IMPORTANT!)
├── vercel.json                   → Vercel Django build config
├── config/
│   ├── settings.py               → Security, DB, Gemini & search env settings
│   ├── urls.py                   → Root URL router
│   └── wsgi.py                   → WSGI entrypoint + lazy SQLite migration on Vercel
├── analyzer/
│   ├── models.py                 → 5 DB tables (Comparison, Internet, Version, Rec, Passport)
│   ├── urls.py                   → App routes
│   ├── views.py                  → Compare, Internet Check, Source DNA, AI Detector, Improver, Citations, PDF
│   ├── feature_views.py          → Evolution Tracker, Source Recommender, Integrity Passport, Dashboard
│   ├── similarity.py             → Pure-Python TF-IDF & cosine similarity
│   ├── internet_check.py         → Excerpt selection, overlap matching, Gemini classification, Risk Highlights
│   ├── gemini_service.py         → Gemini Interactions API, Search Grounding / CSE / Public APIs, Improve Passage
│   ├── ai_detector.py            → AI linguistic pattern analysis (schema-enforced JSON)
│   ├── citation_checker.py       → APA & IEEE citation matching + 4 quality checks
│   ├── evolution.py              → Sentence & word-level diff engine
│   ├── recommender.py            → Keyword/bigram extraction + OpenAlex / Crossref lookup
│   ├── passport.py               → Streaming SHA-256 + HMAC token + SVG QR generator
│   ├── web_sources.py            → SSRF-safe & robots.txt-compliant page fetcher
│   ├── utils.py                  → Extension, size, MIME, magic-byte validation & text extraction
│   ├── tests.py & test_features.py → 44 automated tests
│   └── migrations/
├── templates/                    → Dark glassmorphism HTML templates + _theme_overrides.html
├── docs/                         → Hinglish A-to-Z guide (Markdown + PDF)
└── fastapi_service/main.py       → Optional local FastAPI microservice
```

---

## 4. Saare 10 Features — A to Z

1. **Document Similarity Checker (`/check/`)**: 2 files upload → `utils.validate_upload` → pure-Python TF-IDF + cosine similarity + sentence pairs → `ComparisonHistory` + ReportLab PDF (`/download-report/`).
2. **Internet Plagiarism + Risk Highlights + Source DNA (`/internet-check/`)**: Distinctive excerpts → Gemini Google Search Grounding (or CSE / Wikipedia / Wikibooks / arXiv / MDN / OpenAlex fallback) → SSRF-safe & `robots.txt` fetch → verbatim/trigram/TF-IDF matching → Gemini classification → `build_document_highlights` + `_build_source_dna` + PDF report.
3. **AI Content Detection (`/ai-detection/`)**: `analyzer/ai_detector.py` (min 150 chars, max 18,000 chars) → Gemini Interactions API (`AI_DETECTION_SCHEMA`) → 6 linguistic pattern checks → heuristic score (0–100), classification (`AI-like` / `Human-like` / `Mixed` / `Inconclusive`), sentence breakdown & limitations.
4. **Originality Improver (`/originality-improver/`)**: `gemini_service.improve_passage` (`IMPROVEMENT_SCHEMA`, max 12,000 chars) → 3 ethical academic rewrites (Clear, Formal & Concise, Detailed), changes explanation, copy button, citation reminder (never invents fake references).
5. **Citation & Reference Verification (`/citation-verification/`)**: `analyzer/citation_checker.py` (min 100 chars) → body vs References split → APA author-year & IEEE `[n]` matching → Matched, Missing, Unused, Unclassified + 4 quality checks (Duplicate refs, Incomplete refs, Formatting issues, Repeated citations).
6. **Scan History & Stateless PDF Reports (`/history/`, `/internet-history/`)**: DB history + 24-hour HMAC-signed stateless `POST /internet-report/download/` so Vercel container changes never break PDF downloads.
7. **Document Evolution Tracker (`/evolution/`, `/evolution/<id>/`)**: `analyzer/evolution.py` → `difflib.SequenceMatcher` sentence diff + paired word-level `<del>`/`<ins>` + XSS-safe `html.escape` + stats + Chart.js doughnut + history.
8. **Smart Academic Source Recommendation (`/recommendations/`)**: `analyzer/recommender.py` → unigram/bigram topic extraction → OpenAlex API (no key) with Crossref fallback → abstracts + APA citations sorted by citation count.
9. **Digital Document Integrity Passport (`/passport/`, `/passport/verify/`)**: `analyzer/passport.py` → streaming SHA-256 + `IC-XXXXXXXXXXXX` ID + HMAC-signed token (DB-free verification) + SVG QR + re-upload file verification (`File matches` vs `does NOT match`).
10. **Overview Dashboard & Dark Glass UI (`/dashboard/`, `/`)**: Live KPI rings, Chart.js bar & doughnut charts, sidebar + `Ctrl+K` quick jump, drag-and-drop file upload zones.

---

## 5. Security, Local Run & Deployment

- **Security:** 3-layer upload validation (extension + size + MIME + magic bytes), filename sanitization, SSRF public-IP validation & `robots.txt` cache, CSRF tokens, XSS escaping (`html.escape` + Django auto-escape), `.env` secret isolation.
- **Vercel Lesson:** Vercel reads dependencies from `pyproject.toml` (not `requirements.txt` alone), and runs SQLite in ephemeral `/tmp`. Set a fixed `DJANGO_SECRET_KEY` in Vercel env vars so signed Passport QR codes stay permanently verifiable.
- **Local run (Windows):**
  ```powershell
  pip install -r requirements.txt qrcode
  copy .env.example .env
  python manage.py migrate
  python manage.py check
  python manage.py test analyzer
  python manage.py runserver
  ```

> Demo script, viva Q&A aur full printable layout ke liye [IntelliCheck_Complete_Hinglish_Guide.pdf](IntelliCheck_Complete_Hinglish_Guide.pdf) dekho.
