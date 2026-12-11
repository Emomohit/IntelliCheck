# IntelliCheck

**IntelliCheck** is a full-stack academic integrity and document intelligence platform built with **Django 6**, **FastAPI**, **pure-Python TF-IDF**, **Google Gen AI SDK (`google-genai`)**, **OpenAlex / Crossref**, and a responsive **dark glassmorphism UI**.

**Live Production App:** https://intellicheck-bysiddhi.vercel.app  
**GitHub Repository:** https://github.com/Emomohit/IntelliCheck  
**A-to-Z Hinglish Guide:** [Markdown Guide](docs/PROJECT_GUIDE_HINGLISH.md) · [Printable PDF Guide (13 Pages)](docs/IntelliCheck_Complete_Hinglish_Guide.pdf)

---

## Key Features

### 1. Document Similarity Checker (`/check/`)
- Upload two documents (`.pdf`, `.docx`, or `.txt`) with extension, file size, MIME type, and magic-byte validation (`analyzer/utils.py`).
- Computes overall document similarity and 1-to-1 sentence match pairs using a lightweight pure-Python TF-IDF & cosine similarity engine (`analyzer/similarity.py`), running via FastAPI locally and in-process on Vercel.
- Exports formatted ReportLab PDF similarity reports (`/download-report/`).

### 2. Internet Plagiarism, Document Risk Highlights & Source DNA Mapping (`/internet-check/`)
- Selects representative excerpts (`min 50 words`) and searches public web sources via Gemini Google Search grounding, with automatic fallback to Google Programmable Search (`GOOGLE_SEARCH_API_KEY` + `GOOGLE_SEARCH_CX`) or no-key public APIs (Wikipedia, Wikibooks, arXiv, MDN, OpenAlex).
- Fetches candidate pages safely with public-IP SSRF checks, redirect validation, and per-domain `robots.txt` caching (`analyzer/web_sources.py`).
- Scores exact, near-exact, and paraphrased overlap without double-counting document units, classifies candidate passages with Gemini, renders inline **Document Risk Highlights** (`build_document_highlights`), maps **Source DNA** passage-to-source connections (`_build_source_dna`), and generates downloadable PDF reports (`/internet-report/<id>/` and stateless HMAC-signed `/internet-report/download/`).

### 3. AI Content Detection (`/ai-detection/`)
- Analyzes linguistic patterns (`150`–`18,000` characters) via Gemini Interactions API using a strict JSON schema (`AI_DETECTION_SCHEMA` in `analyzer/ai_detector.py`).
- Reports a heuristic score (`0–100`), classification (`AI-like`, `Human-like`, `Mixed`, `Inconclusive`), writing pattern indicators, sentence-level scores, and explicit accuracy limitations.

### 4. Citation & Reference Verification (`/citation-verification/`)
- Separates document body from `References` / `Bibliography` sections (`min 100 chars`) and matches approximate **APA author-year** and **IEEE numeric** citations (`analyzer/citation_checker.py`).
- Categorizes **Matched**, **Missing References**, **Unused References**, and **Unclassified** entries, plus quality checks for duplicate references, incomplete details, formatting inconsistencies, and repeated in-text citations.

### 5. Ethical AI Originality Improver (`/originality-improver/`)
- Rewrites academic passages (`max 12,000 chars`) with optional discipline context into three distinct academic alternatives (**Clear**, **Formal & Concise**, **Detailed**) via `improve_passage` (`IMPROVEMENT_SCHEMA`).
- Preserves original facts and technical terms, explains what changed, reminds users to cite original sources, and never fabricates references.

### 6. Document Evolution Tracker (`/evolution/`)
- Compares two versions of a document (`analyzer/evolution.py`) using sentence-level and paired word-level `difflib.SequenceMatcher` diffs with XSS-safe HTML escaping (`<del>` / `<ins>`).
- Displays overall sequence similarity, word delta, added/removed/modified/unchanged counts, a **Chart.js** doughnut chart, and persistent comparison history (`/evolution/<id>/`).

### 7. Smart Academic Source Recommendation (`/recommendations/`)
- Extracts key topic unigrams and bigrams from uploaded documents or pasted text (`analyzer/recommender.py`) and queries **OpenAlex** (with **Crossref** fallback) — **no API key required**.
- Suggests relevant research papers sorted by citation count with reconstructed abstracts, DOI links, and ready-to-use APA-style citations.

### 8. Digital Document Integrity Passport (`/passport/`, `/passport/verify/`)
- Computes streaming **SHA-256** fingerprints and byte sizes (`analyzer/passport.py`), assigns a unique `IC-XXXXXXXXXXXX` ID, and issues an **HMAC-signed token** (`django.core.signing`) plus an **SVG QR code**.
- Reuses existing passports for identical file hashes and provides DB-independent verification at `/passport/verify/<token>/` with optional file re-upload checking (`File matches` vs `does NOT match`) or ID lookup.

### 9. Overview Dashboard & Dark Glass UI (`/dashboard/`, `/`)
- Responsive dark purple glassmorphism workspace (`templates/base.html`) with sticky sidebar navigation, `Ctrl+K` quick-jump search, and automatic drag-and-drop file upload zones.
- Live KPI ring cards, **Chart.js** version-similarity bar chart & change-breakdown doughnut chart, quick tool cards, and recent passports/comparisons (`analyzer/feature_views.py`).

### 10. Scan History & PDF Exports (`/history/`, `/internet-history/`)
- Tracks two-document comparisons (`ComparisonHistory`) and internet plagiarism scans (`InternetCheckHistory`) with safe URL filtering and downloadable ReportLab PDF reports.

---

## Tech Stack

| Layer | Technologies |
| --- | --- |
| **Backend & Framework** | Python `3.12+`, Django (`>=6.0,<7.0`), FastAPI + Uvicorn, WhiteNoise |
| **Similarity & Diff Engines** | Pure-Python TF-IDF & cosine similarity (`analyzer/similarity.py`), Python `difflib` (`analyzer/evolution.py`) |
| **AI & Web / Academic APIs** | `google-genai` (`>=3.0.0`), Google Programmable Search (optional), OpenAlex, Crossref, Wikipedia, Wikibooks, arXiv, MDN |
| **Security & Integrity** | SHA-256 (`hashlib`), Django HMAC `signing`, `qrcode` (SVG), 3-layer upload validation, public-IP SSRF & `robots.txt` guards |
| **Document Parsing & PDFs** | PyMuPDF (`<2.0`), `python-docx`, `lxml`, ReportLab (`>=4.2.0`) |
| **Frontend** | Bootstrap 5.3.3, Bootstrap Icons, Chart.js 4.4.3, custom dark glassmorphism CSS |
| **Database & Hosting** | SQLite (`db.sqlite3` locally; `/tmp/intellicheck_db.sqlite3` on Vercel), Vercel serverless Python runtime |

---

## Project Structure

```text
IntelliCheck/
├── analyzer/
│   ├── management/commands/
│   │   └── check_gemini.py       # CLI check for Gemini API & search grounding
│   ├── migrations/               # Database schema migrations (0001 - 0003)
│   ├── admin.py
│   ├── ai_detector.py            # Gemini schema-enforced AI linguistic pattern analyzer
│   ├── citation_checker.py       # APA/IEEE citation & reference verification engine
│   ├── evolution.py              # Sentence & word-level version diff engine
│   ├── feature_views.py          # Evolution, Source Recommender, Passport & Dashboard views
│   ├── gemini_service.py         # Gemini Interactions API, search providers & improve_passage
│   ├── internet_check.py         # Internet plagiarism pipeline + Risk Highlights
│   ├── models.py                 # ComparisonHistory, InternetCheckHistory, VersionComparison, RecommendationHistory, IntegrityPassport
│   ├── passport.py               # Streaming SHA-256, HMAC token signing & SVG QR generation
│   ├── recommender.py            # Topic extraction + OpenAlex / Crossref paper recommendations
│   ├── similarity.py             # Pure-Python TF-IDF & cosine similarity engine
│   ├── test_features.py          # Unit & view tests for Evolution, Recommender, Passport, AI, Citations, Improver & Risk DNA
│   ├── tests.py                  # Core upload, TF-IDF, SSRF, Gemini & PDF report tests
│   ├── urls.py                   # App URL routing
│   ├── utils.py                  # Extension, size, MIME & magic-byte validation + PDF/DOCX/TXT extraction
│   ├── views.py                  # Compare, Internet Check, Source DNA, AI Detection, Citations, Improver & PDF views
│   └── web_sources.py            # SSRF-safe & robots.txt-compliant page fetcher
├── config/
│   ├── asgi.py
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py                   # WSGI entrypoint + lazy SQLite migration on Vercel
├── docs/
│   ├── IntelliCheck_Complete_Hinglish_Guide.pdf
│   └── PROJECT_GUIDE_HINGLISH.md
├── fastapi_service/
│   └── main.py                   # FastAPI microservice (/ and /compare)
├── templates/                    # Dark glassmorphism templates + _theme_overrides.html
├── .env.example                  # Safe environment variable template
├── .vercelignore
├── manage.py
├── pyproject.toml                # Python >=3.12 dependencies (used by Vercel) & entrypoint
├── requirements.txt              # Local pip dependencies
└── vercel.json
```

---

## Local Setup

### Prerequisites
- Python `3.12+`

### 1. Create a Virtual Environment & Install Dependencies
```bash
python -m venv .venv
# Windows:
.venv\Scripts\activate
# macOS/Linux:
source .venv/bin/activate

pip install -r requirements.txt qrcode
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env` and fill in your values (never commit `.env`):
```bash
cp .env.example .env
```
> **Note:** Two-Document Comparison, Evolution Tracker, Citation Verification, Source Recommendation, Integrity Passport, and Dashboard work **without** any API key. `GEMINI_API_KEY` is required for Internet Plagiarism Check, AI Content Detection, and Originality Improver.

### 3. Run Database Migrations
```bash
python manage.py migrate
```

### 4. Verify Gemini Configuration (Optional)
```bash
python manage.py check_gemini --search
```

### 5. Run the Application Locally
Start the FastAPI similarity service in one terminal:
```bash
uvicorn fastapi_service.main:app --host 127.0.0.1 --port 8001
```
Start the Django server in a second terminal:
```bash
python manage.py runserver
```
Open `http://127.0.0.1:8000/`.

---

## Running Tests & Checks

All **44** automated unit and integration tests reside in `analyzer/tests.py` and `analyzer/test_features.py`:

```bash
python manage.py check
python manage.py test analyzer --verbosity=2
```

---

## Environment Variables

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `DJANGO_SECRET_KEY` | Production | Dev fallback | Cryptographic Django key (keep fixed in production so signed Passport QR links stay valid) |
| `DEBUG` | No | `True` (`False` on Vercel) | Django debug mode |
| `GEMINI_API_KEY` | For AI / Web Check | — | Google Gemini API key (Internet Check, AI Detection, Originality Improver) |
| `GEMINI_MODEL` | No | `gemini-3.5-flash-lite` | Gemini model name |
| `GEMINI_TIMEOUT_SECONDS` | No | `45` | Gemini API request timeout |
| `SEARCH_PROVIDER` | No | `auto` | `auto` \| `google_cse` \| `public` |
| `GOOGLE_SEARCH_API_KEY` | Optional | — | Google Programmable Search API key |
| `GOOGLE_SEARCH_CX` | Optional | — | Google Programmable Search engine ID |
| `INTERNET_CHECK_MAX_EXCERPTS` | No | `6` | Max excerpts searched per document |
| `INTERNET_CHECK_MAX_SOURCES` | No | `12` | Max public sources fetched per scan |
| `SOURCE_FETCH_TIMEOUT_SECONDS` | No | `12` | HTTP timeout for fetching source pages |
| `MAX_UPLOAD_SIZE_MB` | No | `10` (`4` on Vercel) | Per-file upload limit |
| `FASTAPI_URL` | No | `http://127.0.0.1:8001/compare` | External FastAPI URL (leave blank on Vercel) |
| `ALLOWED_HOSTS` | Optional | `.vercel.app, localhost, ...` | Comma-separated host overrides |
| `CSRF_TRUSTED_ORIGINS` | Optional | `https://*.vercel.app` | Comma-separated CSRF origin overrides |

---

## Vercel Deployment Notes

- `pyproject.toml` declares Python `>=3.12`, all runtime dependencies (including `qrcode>=7.4.2`), and `[tool.vercel] entrypoint = "config.wsgi:application"`.
- `vercel.json` enforces `"framework": "django"` and configures `maxDuration: 60` for `config/wsgi.py`.
- Two-document comparison runs in-process on Vercel (`analyzer/similarity.py`), eliminating external FastAPI hosting requirements.
- **Upload Limit:** Vercel serverless functions cap request bodies at 4.5 MB, so `MAX_UPLOAD_SIZE_MB` defaults to `4` on Vercel.
- **Stateless Integrity & Database Note:** Without an external managed database, SQLite runs ephemerally in `/tmp/intellicheck_db.sqlite3` per serverless instance (auto-migrated on cold start in `config/wsgi.py`). To keep verification reliable across container restarts, Integrity Passport QR tokens (`analyzer/passport.py`) and post-scan internet PDF downloads (`POST /internet-report/download/`) use HMAC-signed tokens rather than depending on database persistence.
