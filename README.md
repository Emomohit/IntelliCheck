# IntelliCheck

AI-powered plagiarism and document similarity detection system built with Django, FastAPI, pure-Python TF-IDF analysis, and the Google Gen AI SDK (`google-genai`).

**Live Production App:** https://intellicheck-bysiddhi.vercel.app

---

## Features

- **Two-Document Similarity Check (`/check/`):**
  - Upload two documents in `.pdf`, `.docx`, or `.txt` format with extension, size, MIME, and magic-byte validation.
  - Computes overall document TF-IDF cosine similarity and sentence-level match pairs (`analyzer/similarity.py` & `fastapi_service/main.py`).
  - Exports downloadable PDF similarity reports (`/download-report/`) via ReportLab.
- **Internet Plagiarism Check (`/internet-check/`):**
  - Extracts representative document excerpts and searches public web sources via Gemini Google Search grounding (`google-genai` Interactions API), with automatic fallback to Google Programmable Search (`GOOGLE_SEARCH_API_KEY` + `GOOGLE_SEARCH_CX`) or public Wikipedia, Wikibooks, arXiv, MDN, and OpenAlex APIs.
  - Fetches candidate pages safely with public-IP SSRF checks, redirect validation, and per-domain `robots.txt` caching (`analyzer/web_sources.py`).
  - Evaluates exact, near-exact, and paraphrased overlap without double-counting document units, classifies candidate passages with Gemini, and generates downloadable PDF reports (`/internet-report/<id>/` and stateless `/internet-report/download/`).
- **Check History (`/history/`, `/internet-history/`):**
  - Tracks previous two-document comparisons and internet plagiarism scans with source breakdowns and PDF downloads.

---

## Tech Stack

- **Web Framework:** Django (`>=6.0,<7.0`), WhiteNoise, Bootstrap 5.3.3
- **Comparison API:** FastAPI + Uvicorn (HTTP microservice locally; in-process fallback on Vercel)
- **Similarity Engine:** Pure-Python TF-IDF vectorizer & cosine similarity (`analyzer/similarity.py`)
- **AI & Web Search:** `google-genai` (`>=3.0.0`), Google Custom Search JSON API / Wikipedia & OpenAlex fallback
- **Document Processing & PDF Reports:** PyMuPDF (`<2.0`), `python-docx`, `lxml`, ReportLab
- **Database:** SQLite (`db.sqlite3` locally; `/tmp/intellicheck_db.sqlite3` on Vercel)

---

## Project Structure

```text
IntelliCheck/
├── analyzer/
│   ├── management/commands/
│   │   └── check_gemini.py       # CLI check for Gemini API & search grounding
│   ├── migrations/
│   ├── admin.py
│   ├── gemini_service.py         # Gemini Interactions API + search providers
│   ├── internet_check.py         # Internet plagiarism detection pipeline
│   ├── models.py                 # ComparisonHistory & InternetCheckHistory
│   ├── similarity.py             # Pure-Python TF-IDF & cosine similarity engine
│   ├── tests.py                  # Automated unit & integration tests
│   ├── urls.py
│   ├── utils.py                  # File validation & PDF/DOCX/TXT extraction
│   ├── views.py                  # Web views & ReportLab PDF generation
│   └── web_sources.py            # SSRF-safe & robots.txt-compliant page fetcher
├── config/
│   ├── asgi.py
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py                   # WSGI entrypoint + lazy SQLite init on Vercel
├── fastapi_service/
│   └── main.py                   # FastAPI microservice (/ and /compare)
├── templates/                    # Django HTML templates
├── .env.example                  # Safe environment variable template
├── .vercelignore
├── manage.py
├── pyproject.toml                # Python >=3.12 dependencies & Vercel entrypoint
├── requirements.txt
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

pip install -r requirements.txt
```

### 2. Configure Environment Variables
Copy `.env.example` to `.env` and fill in your values (never commit `.env`):
```bash
cp .env.example .env
```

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

## Running Tests

```bash
python manage.py check
python manage.py test -v 2
```

---

## Environment Variables

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `DJANGO_SECRET_KEY` | Production | Dev fallback | Cryptographic Django secret key |
| `DEBUG` | No | `True` (`False` on Vercel) | Django debug mode |
| `GEMINI_API_KEY` | For Internet Check | — | Google Gemini API key |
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

- `pyproject.toml` declares Python `>=3.12`, dependencies, and `[tool.vercel] entrypoint = "config.wsgi:application"`.
- `vercel.json` enforces `"framework": "django"` and configures `maxDuration: 60` for `config/wsgi.py`.
- Two-document comparison runs in-process on Vercel (`analyzer/similarity.py`), eliminating cold-start latency and external FastAPI hosting requirements.
- **Upload Limit:** Vercel serverless functions cap request bodies at 4.5 MB, so `MAX_UPLOAD_SIZE_MB` defaults to `4` on Vercel.
- **Database Note:** Without an external managed database, SQLite runs ephemerally in `/tmp/intellicheck_db.sqlite3` per serverless instance; immediate post-scan internet PDF reports use an HMAC-signed `POST /internet-report/download/` endpoint so downloads remain reliable across serverless containers.

## New & Integrated Features

- **Document Evolution Tracker** (`/evolution/`) - upload two versions; sentence and word-level diff, stats, chart and history.
- **Smart Academic Source Recommendation** (`/recommendations/`) - extracts topics and suggests papers via OpenAlex/Crossref (no API key).
- **Digital Document Integrity Passport** (`/passport/`) - SHA-256, unique ID and signed QR; verify at `/passport/verify/`.
- **AI Content Detection** (`/ai-detection/`) - heuristic linguistic pattern analysis with sentence-level indicators and explicit limitations.
- **Citation & Reference Verification** (`/citation-verification/`) - approximate APA author-year and IEEE numeric matching plus bibliography quality checks.
- **Originality Improver** (`/originality-improver/`) - 3 ethical academic rewrites with attribution reminders.
- **Document Risk Highlights & Source DNA Mapping** (`/internet-check/`) - highlights matching spans directly in the uploaded text and visualizes passage-to-source connections.
- **Overview Dashboard** (`/dashboard/`) - activity counters, charts, and dark glassmorphism sidebar workspace.
- **Complete Hinglish A-to-Z Guide** - available in [docs/PROJECT_GUIDE_HINGLISH.md](docs/PROJECT_GUIDE_HINGLISH.md) and [docs/IntelliCheck_Complete_Hinglish_Guide.pdf](docs/IntelliCheck_Complete_Hinglish_Guide.pdf).

