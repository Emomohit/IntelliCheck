"""Gemini API access and web search integration for internet plagiarism check.

Uses the official Google Gen AI SDK (``google-genai``) and the Interactions
API. Primary web discovery uses Gemini's documented Google Search grounding
tool (``{"type": "google_search"}``): only URLs returned by the API as
``url_citation`` annotations are used. URLs written in the model's free text
are never trusted.

Fallbacks when Google Search grounding is unavailable on the current Gemini
API tier:
1. Google Programmable Search (Custom Search JSON API), if
   ``GOOGLE_SEARCH_API_KEY`` and ``GOOGLE_SEARCH_CX`` are set in ``.env``.
2. Official no-key public search APIs (Wikipedia Action API and OpenAlex
   Works API), transparently noted in the result and PDF report.

API keys are read from settings (loaded from the root .env file) and are never
logged, printed or sent to templates.
"""

import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from django.conf import settings
from lxml import etree as lxml_etree

from .similarity import ENGLISH_STOP_WORDS

logger = logging.getLogger(__name__)

PUBLIC_API_USER_AGENT = "IntelliCheckBot/1.0 (https://intellicheck-bysiddhi.vercel.app; plagiarism checker)"


class GeminiError(Exception):
    """Base error with a user-friendly message."""

    def __init__(self, user_message, kind='api_error'):
        super().__init__(user_message)
        self.user_message = user_message
        self.kind = kind


class GeminiConfigError(GeminiError):
    pass


CLASSIFICATIONS = {
    'exact_match': 'Exact match',
    'near_exact_match': 'Near-exact match',
    'paraphrased_similarity': 'Paraphrased similarity',
    'not_meaningful': 'Not a meaningful match',
}


def is_configured():
    return bool(settings.GEMINI_API_KEY)


def is_cse_configured():
    return bool(settings.GOOGLE_SEARCH_API_KEY and settings.GOOGLE_SEARCH_CX)


def _get_client():
    if not settings.GEMINI_API_KEY:
        raise GeminiConfigError(
            "Internet check is not configured: GEMINI_API_KEY is missing. "
            "Add it to the .env file in the project root and restart the Django server.",
            kind='missing_key',
        )
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise GeminiConfigError(
            "The Google Gen AI SDK is unavailable in this Python environment. "
            "Ensure google-genai is installed and supported by the runtime.",
            kind='sdk_missing',
        ) from exc
    # Disable long internal retry backoff on 429/503 so quota errors surface immediately.
    return genai.Client(
        api_key=settings.GEMINI_API_KEY,
        http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
    )


def _translate_error(exc):
    """Map SDK / network exceptions to a GeminiError without leaking secrets."""
    status = getattr(exc, 'status_code', None) or getattr(exc, 'code', None)
    name = type(exc).__name__
    text = str(exc).lower()

    if status == 401 or 'api_key_invalid' in text or 'api key not valid' in text:
        return GeminiError(
            "The Gemini API key is invalid or does not have permission. "
            "Check GEMINI_API_KEY in your .env file.",
            kind='invalid_key',
        )
    if status == 400 and ('api key' in text or 'api_key' in text):
        return GeminiError(
            "The Gemini API key is invalid. Check GEMINI_API_KEY in your .env file.",
            kind='invalid_key',
        )
    if status in (400, 403) and any(
        hint in text for hint in ('grounding', 'google_search', 'search tool', 'free tier', 'billing')
    ):
        return GeminiError(
            f"Google Search grounding is not enabled for model '{settings.GEMINI_MODEL}' "
            "on your current API plan. Set a grounding-supported GEMINI_MODEL or enable "
            "billing in Google AI Studio, or configure GOOGLE_SEARCH_API_KEY and "
            "GOOGLE_SEARCH_CX in .env for Google Programmable Search.",
            kind='grounding_unavailable',
        )
    if status == 403:
        return GeminiError(
            "The Gemini API key does not have permission for this request. "
            "Check GEMINI_API_KEY and GEMINI_MODEL in your .env file.",
            kind='invalid_key',
        )
    if status == 404 or ('model' in text and 'not found' in text):
        return GeminiError(
            f"The Gemini model '{settings.GEMINI_MODEL}' is not available for this API key. "
            "Set GEMINI_MODEL in .env to a model your account can use.",
            kind='model_not_found',
        )
    if status == 429 or 'resource_exhausted' in text or 'quota' in text:
        return GeminiError(
            "Gemini API quota or rate limit reached. Please wait a few minutes and try again, "
            "or check your plan and billing in Google AI Studio.",
            kind='quota',
        )
    if 'timeout' in name.lower() or 'timed out' in text:
        return GeminiError(
            "The Gemini API did not respond in time. Please try again.",
            kind='timeout',
        )
    if 'connect' in name.lower() or 'connection' in text:
        return GeminiError(
            "Could not connect to the Gemini API. Check your internet connection.",
            kind='connection',
        )
    if status and int(status) >= 500:
        return GeminiError(
            "The Gemini API is temporarily unavailable. Please try again later.",
            kind='server',
        )
    if status == 400:
        return GeminiError(
            "The Gemini API rejected the request. The selected model may not support "
            "Google Search grounding; try another GEMINI_MODEL in .env.",
            kind='bad_request',
        )
    return GeminiError("The Gemini API request failed. Please try again later.")


RETRYABLE_KINDS = {'timeout', 'server', 'connection'}


def _create_interaction(client, max_attempts=2, **kwargs):
    last_error = None
    for attempt in range(max_attempts):
        try:
            return client.interactions.create(
                model=settings.GEMINI_MODEL,
                store=False,  # do not retain document text server-side
                timeout=float(settings.GEMINI_TIMEOUT_SECONDS),
                **kwargs,
            )
        except GeminiError:
            raise
        except Exception as exc:  # SDK raises several error families
            last_error = _translate_error(exc)
            logger.warning("Gemini request failed (%s, kind=%s)", type(exc).__name__, last_error.kind)
            if last_error.kind not in RETRYABLE_KINDS or attempt == max_attempts - 1:
                raise last_error
            time.sleep(2 * (attempt + 1))
    raise last_error


def _iter_steps(interaction):
    return getattr(interaction, 'steps', None) or []


def _extract_output_text(interaction):
    text = getattr(interaction, 'output_text', None)
    if text:
        return text
    parts = []
    for step in _iter_steps(interaction):
        if getattr(step, 'type', None) == 'model_output':
            for block in (getattr(step, 'content', None) or []):
                if getattr(block, 'type', None) == 'text' and getattr(block, 'text', None):
                    parts.append(block.text)
    return '\n'.join(parts)


def _keyword_query(excerpt, max_terms=5):
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'-]{1,}", excerpt or '')
    non_stop = [w for w in words if w.lower() not in ENGLISH_STOP_WORDS]
    if not non_stop:
        return ' '.join(words[:max_terms])

    # Prioritize capitalized proper nouns/acronyms (excluding index 0) and distinctive longer words,
    # while keeping original word order so search engines match topics accurately.
    scored = []
    for idx, w in enumerate(non_stop):
        is_proper = (idx > 0 and w[0].isupper()) or (w.isupper() and len(w) >= 2)
        score = (2 if is_proper else 0) + (1 if len(w) >= 6 else 0)
        scored.append((score, idx, w))
    top_indices = {idx for _, idx, _ in sorted(scored, key=lambda item: (-item[0], item[1]))[:max_terms]}
    selected = [non_stop[i] for i in range(len(non_stop)) if i in top_indices]
    return ' '.join(selected or non_stop[:max_terms])


def search_with_google_cse(excerpt):
    """Search Google Programmable Search Engine for an excerpt.

    Requires GOOGLE_SEARCH_API_KEY and GOOGLE_SEARCH_CX in .env.
    Never logs request URLs or query parameters that include the API key.
    """
    if not is_cse_configured():
        raise GeminiConfigError(
            "Google Programmable Search is not configured. Set GOOGLE_SEARCH_API_KEY and "
            "GOOGLE_SEARCH_CX in .env.",
            kind='missing_cse',
        )

    words = excerpt.split()
    phrase = ' '.join(words[:12])
    query = f'"{phrase}"' if len(phrase) <= 120 else ' '.join(words[:16])

    try:
        resp = requests.get(
            "https://www.googleapis.com/customsearch/v1",
            params={
                'key': settings.GOOGLE_SEARCH_API_KEY,
                'cx': settings.GOOGLE_SEARCH_CX,
                'q': query,
                'num': 8,
            },
            timeout=settings.SOURCE_FETCH_TIMEOUT_SECONDS,
        )
    except requests.Timeout:
        raise GeminiError("Google Programmable Search timed out. Please try again.", kind='timeout')
    except requests.RequestException as exc:
        logger.warning("Google Programmable Search connection failed (%s)", type(exc).__name__)
        raise GeminiError(
            "Could not connect to Google Programmable Search. Check your internet connection.",
            kind='connection',
        )

    if resp.status_code in (400, 401, 403):
        raise GeminiError(
            "Google Programmable Search rejected the request. Check GOOGLE_SEARCH_API_KEY and "
            "GOOGLE_SEARCH_CX in your .env file.",
            kind='invalid_cse_key',
        )
    if resp.status_code == 429:
        raise GeminiError(
            "Google Programmable Search quota limit reached. Please try again later.",
            kind='quota',
        )
    if resp.status_code >= 500:
        raise GeminiError("Google Programmable Search is temporarily unavailable.", kind='server')
    if resp.status_code != 200:
        raise GeminiError("Google Programmable Search request failed.", kind='search_error')

    data = resp.json()
    urls, seen = [], set()
    for item in (data.get('items') or []):
        url = item.get('link')
        if url and url not in seen:
            seen.add(url)
            urls.append({'url': url, 'title': str(item.get('title') or '')[:300]})
    return {'urls': urls, 'queries': [query[:300]], 'provider': 'google_cse'}


def search_with_public_apis(excerpt):
    """Search official no-key public APIs (Wikipedia, OpenAlex, arXiv, MDN, Wikibooks).

    Used when Gemini Google Search grounding is unavailable on the user's API
    tier and Google Programmable Search is not configured.
    """
    query = _keyword_query(excerpt, max_terms=5)
    broad_query = _keyword_query(excerpt, max_terms=3)
    if not query:
        return {'urls': [], 'queries': [], 'provider': 'public_apis'}

    headers = {'User-Agent': PUBLIC_API_USER_AGENT}
    timeout = min(settings.SOURCE_FETCH_TIMEOUT_SECONDS, 6)

    def _wiki_search(host, limit=4, allow_broad=True):
        results = []
        queries_to_try = [query, broad_query] if (allow_broad and broad_query and broad_query != query) else [query]
        for q in queries_to_try:
            resp = None
            for attempt in range(2):
                resp = requests.get(
                    f"https://{host}/w/api.php",
                    params={
                        'action': 'query',
                        'generator': 'search',
                        'gsrsearch': q,
                        'gsrlimit': limit,
                        'prop': 'info',
                        'inprop': 'url',
                        'format': 'json',
                    },
                    headers=headers,
                    timeout=timeout,
                )
                if resp.status_code in (429, 503) and attempt == 0:
                    time.sleep(0.5)
                    continue
                break
            if resp.status_code == 200:
                pages = (resp.json().get('query') or {}).get('pages') or {}
                for page in sorted(pages.values(), key=lambda p: p.get('index', 999)):
                    results.append((page.get('fullurl'), page.get('title')))
                if results:
                    break
            else:
                logger.warning("Wiki search %s returned HTTP %s", host, resp.status_code)
        return results

    def _search_wikipedia():
        return _wiki_search("en.wikipedia.org", limit=4, allow_broad=True)

    def _search_wikibooks():
        return _wiki_search("en.wikibooks.org", limit=2, allow_broad=False)

    def _search_openalex():
        oa = requests.get(
            "https://api.openalex.org/works",
            params={
                'search': query,
                'per-page': 4,
                'select': 'title,primary_location,open_access',
            },
            headers=headers,
            timeout=timeout,
        )
        oa_items, landing_items = [], []
        if oa.status_code == 200:
            for work in (oa.json().get('results') or []):
                oa_url = (work.get('open_access') or {}).get('oa_url')
                landing = (work.get('primary_location') or {}).get('landing_page_url')
                if oa_url:
                    oa_items.append((oa_url, work.get('title')))
                elif landing:
                    landing_items.append((landing, work.get('title')))
        return oa_items + landing_items

    def _search_arxiv():
        ax = requests.get(
            "https://export.arxiv.org/api/query",
            params={'search_query': f'all:{query}', 'max_results': 2},
            headers=headers,
            timeout=timeout,
        )
        if ax.status_code != 200 or not ax.content:
            return []
        parser = lxml_etree.XMLParser(resolve_entities=False, no_network=True, recover=True)
        root = lxml_etree.fromstring(ax.content, parser=parser)
        ns = {'atom': 'http://www.w3.org/2005/Atom'}
        out = []
        for entry in root.findall('atom:entry', ns):
            entry_id = (entry.findtext('atom:id', default='', namespaces=ns) or '').strip()
            title = ' '.join((entry.findtext('atom:title', default='', namespaces=ns) or '').split())
            if entry_id.startswith(('http://', 'https://')):
                out.append((entry_id.replace('http://', 'https://', 1), title))
        return out

    def _search_mdn():
        mdn = requests.get(
            "https://developer.mozilla.org/api/v1/search",
            params={'q': query, 'size': 2},
            headers=headers,
            timeout=timeout,
        )
        if mdn.status_code != 200:
            return []
        out = []
        for doc in (mdn.json().get('documents') or [])[:2]:
            rel = doc.get('mdn_url') or ''
            if rel.startswith('/'):
                out.append(('https://developer.mozilla.org' + rel, doc.get('title') or ''))
        return out

    providers = [
        ('wikipedia', _search_wikipedia),
        ('openalex', _search_openalex),
        ('arxiv', _search_arxiv),
        ('mdn', _search_mdn),
        ('wikibooks', _search_wikibooks),
    ]

    urls, seen = [], set()
    failures = 0
    per_provider = {}
    with ThreadPoolExecutor(max_workers=len(providers)) as pool:
        future_map = {name: pool.submit(fn) for name, fn in providers}
        for name, fut in future_map.items():
            try:
                per_provider[name] = fut.result()
            except requests.RequestException as exc:
                logger.warning("Public search %s failed (%s)", name, type(exc).__name__)
                failures += 1
                per_provider[name] = []
            except Exception as exc:
                logger.warning("Public search %s parse failed (%s)", name, type(exc).__name__)
                per_provider[name] = []

    # Interleave results across providers so Wikipedia, MDN, arXiv, OpenAlex, and Wikibooks
    # each get represented in top slots before secondary matches from one source fill the queue.
    max_items = max((len(per_provider.get(name, [])) for name, _ in providers), default=0)
    for idx in range(max_items):
        for name, _ in providers:
            items = per_provider.get(name, [])
            if idx < len(items):
                url, title = items[idx]
                if url and url not in seen:
                    seen.add(url)
                    urls.append({'url': url, 'title': str(title or '')[:300]})

    if failures == len(providers) and not urls:
        raise GeminiError(
            "Could not reach public search APIs. Check your internet connection and try again.",
            kind='connection',
        )

    return {'urls': urls, 'queries': [query[:300]], 'provider': 'public_apis'}


def _search_with_gemini_grounding(excerpt, client):
    prompt = (
        "You are assisting a plagiarism checker. Use Google Search to find publicly "
        "accessible web pages that contain the passage below word-for-word or with only "
        "minor wording changes. Search for the exact passage in quotation marks first, then "
        "for a shorter distinctive part of it.\n\n"
        f"Passage:\n\"{excerpt}\"\n\n"
        "In your reply, briefly list each page you found that contains this or very similar "
        "wording and cite it. Do not list pages that only discuss the same topic. If you find "
        "no such page, reply exactly: NO_MATCH"
    )
    interaction = _create_interaction(
        client,
        input=prompt,
        tools=[{"type": "google_search"}],
        generation_config={"thinking_level": "low"},
    )

    urls, queries, seen = [], [], set()
    for step in _iter_steps(interaction):
        step_type = getattr(step, 'type', None)
        if step_type == 'google_search_call':
            args = getattr(step, 'arguments', None)
            for q in (getattr(args, 'queries', None) or []):
                if q:
                    queries.append(str(q)[:300])
        elif step_type == 'model_output':
            for block in (getattr(step, 'content', None) or []):
                if getattr(block, 'type', None) != 'text':
                    continue
                for ann in (getattr(block, 'annotations', None) or []):
                    if getattr(ann, 'type', None) != 'url_citation':
                        continue
                    url = getattr(ann, 'url', None)
                    if url and url not in seen:
                        seen.add(url)
                        urls.append({'url': url, 'title': (getattr(ann, 'title', '') or '')[:300]})
    return {'urls': urls, 'queries': queries, 'provider': 'gemini_grounding'}


def _can_generate_without_grounding(client):
    """Distinguish Free-Tier grounding quota (429 on google_search) from global quota exhaustion."""
    try:
        _create_interaction(
            client,
            max_attempts=1,
            input="OK",
            generation_config={"thinking_level": "low"},
        )
        return True
    except GeminiError:
        return False


def search_sources_for_excerpt(excerpt, client=None, provider_override=None):
    """Discover public source URLs for one excerpt.

    Uses Google Search grounding via Gemini by default, or falls back to
    Google Programmable Search (when configured) or public Wikipedia/OpenAlex
    APIs if grounding is unavailable on the user's Gemini API tier.
    """
    provider = provider_override or getattr(settings, 'SEARCH_PROVIDER', 'auto')
    if provider == 'google_cse':
        return search_with_google_cse(excerpt)
    if provider in ('public', 'public_apis'):
        return search_with_public_apis(excerpt)

    client = client or _get_client()
    if provider == 'gemini_grounding':
        return _search_with_gemini_grounding(excerpt, client)

    try:
        return _search_with_gemini_grounding(excerpt, client)
    except GeminiError as exc:
        grounding_blocked = exc.kind in ('grounding_unavailable', 'bad_request')
        if exc.kind == 'quota' and _can_generate_without_grounding(client):
            grounding_blocked = True
        if grounding_blocked:
            if is_cse_configured():
                logger.info("Falling back to Google Programmable Search (reason=%s)", exc.kind)
                res = search_with_google_cse(excerpt)
                res['fallback_reason'] = 'grounding_unavailable'
                return res
            logger.info("Falling back to public Wikipedia/OpenAlex search (reason=%s)", exc.kind)
            res = search_with_public_apis(excerpt)
            res['fallback_reason'] = 'grounding_unavailable'
            return res
        raise


CLASSIFICATION_SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "classification": {
                        "type": "string",
                        "enum": list(CLASSIFICATIONS.keys()),
                    },
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "explanation": {"type": "string"},
                },
                "required": ["id", "classification", "confidence", "explanation"],
            },
        }
    },
    "required": ["results"],
}


def classify_matches(pairs, client=None):
    """Ask Gemini to classify candidate (document, source) passage pairs.

    ``pairs`` is a list of dicts with keys id, document_text, source_text.
    Gemini only sees text that was actually extracted from the source page.
    Returns {id: {"classification", "confidence", "explanation"}}.
    """
    if not pairs:
        return {}
    client = client or _get_client()

    items = [
        {"id": p['id'], "document_passage": p['document_text'], "source_passage": p['source_text']}
        for p in pairs
    ]
    prompt = (
        "You are a careful plagiarism analyst. For each item, compare the DOCUMENT passage "
        "with the SOURCE passage, which was extracted verbatim from a public web page. "
        "Classify each item using only the text provided:\n"
        "- exact_match: the document passage reproduces the source wording verbatim "
        "(ignoring case, punctuation and whitespace).\n"
        "- near_exact_match: mostly identical wording with small edits (a few words changed, "
        "added, removed or reordered).\n"
        "- paraphrased_similarity: the same specific idea expressed in substantially "
        "different wording.\n"
        "- not_meaningful: generic or common phrases, boilerplate, only the same topic, "
        "or the passages do not really correspond.\n"
        "Give a confidence between 0 and 1 and a one-sentence explanation (max 30 words). "
        "Do not invent text; judge only what is given. Return one result per id.\n\n"
        f"ITEMS (JSON):\n{json.dumps(items, ensure_ascii=False)}"
    )
    interaction = _create_interaction(
        client,
        input=prompt,
        generation_config={"thinking_level": "low"},
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": CLASSIFICATION_SCHEMA,
        },
    )
    raw = (_extract_output_text(interaction) or '').strip()
    if raw.startswith('```'):
        raw = raw.strip('`').lstrip('json').strip()
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise GeminiError("Gemini returned an unreadable classification response.", kind='parse')

    valid_ids = {p['id'] for p in pairs}
    results = {}
    for item in (data.get('results') or []):
        try:
            item_id = int(item.get('id'))
        except (TypeError, ValueError):
            continue
        cls = item.get('classification')
        if item_id not in valid_ids or cls not in CLASSIFICATIONS:
            continue
        try:
            conf = max(0.0, min(1.0, float(item.get('confidence', 0))))
        except (TypeError, ValueError):
            conf = 0.0
        results[item_id] = {
            'classification': cls,
            'confidence': conf,
            'explanation': str(item.get('explanation', ''))[:400],
        }
    return results


def test_connection(check_search=False):
    """Verify Gemini API connectivity (and optionally web search discovery)."""
    client = _get_client()
    interaction = _create_interaction(
        client,
        max_attempts=1,
        input="Reply with the single word OK.",
        generation_config={"thinking_level": "low"},
    )
    reply = (_extract_output_text(interaction) or '').strip()
    search_status = None
    if check_search:
        try:
            found = search_sources_for_excerpt(
                "Python is a high-level, general-purpose programming language.",
                client=client,
            )
            provider = found.get('provider', 'unknown')
            fb = f", fallback from grounding" if found.get('fallback_reason') else ""
            search_status = f"OK via {provider}{fb} ({len(found['urls'])} source(s) found)"
        except GeminiError as exc:
            search_status = f"UNAVAILABLE ({exc.kind}: {exc.user_message})"
    return {'reply': reply, 'search_status': search_status}


IMPROVEMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "alternatives": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "version": {"type": "string"},
                    "text": {"type": "string"},
                    "changes": {"type": "string"},
                },
                "required": ["version", "text", "changes"],
            },
        },
        "citation_suggestion": {"type": "string"},
        "important_note": {"type": "string"},
    },
    "required": [
        "alternatives",
        "citation_suggestion",
        "important_note",
    ],
}


def improve_passage(passage, context="", client=None):
    """Generate three academic rewrites of a supplied passage.

    The original meaning must be preserved. The function does not
    claim that rewritten text is plagiarism-free and must not invent
    references or citations.
    """
    passage = str(passage or "").strip()
    context = str(context or "").strip()

    if not passage:
        raise GeminiError(
            "Please provide a passage to improve.",
            kind="invalid_input",
        )

    if len(passage) > 12000:
        raise GeminiError(
            "The passage is too long. Please provide a shorter passage.",
            kind="invalid_input",
        )

    client = client or _get_client()

    prompt = f"""
You are an academic writing assistant.

Improve the following passage ethically and academically.

IMPORTANT RULES:
1. Preserve the original meaning, facts, arguments and technical terms.
2. Do not change numerical values, names or factual claims.
3. Generate exactly THREE genuinely different academic alternatives.
4. Improve clarity, sentence structure, grammar and academic flow.
5. Do not merely replace words with synonyms.
6. Do not add unsupported facts or arguments.
7. Do not claim that any alternative is plagiarism-free.
8. Never invent books, authors, papers, URLs or references.
9. If the passage uses ideas that need attribution, suggest that the
   original source should be cited.
10. If no source information is provided, explicitly say that the
    original source details are needed for a proper citation.

CONTEXT (if provided):
{context if context else "No additional context provided."}

ORIGINAL PASSAGE:
{passage}

Return exactly three alternatives:
- Version 1: Clear academic writing
- Version 2: Formal and concise academic writing
- Version 3: Detailed academic writing

For each alternative, explain briefly what was improved.
Also provide a citation suggestion and an important note.
"""

    interaction = _create_interaction(
        client,
        input=prompt,
        generation_config={"thinking_level": "low"},
        response_format={
            "type": "text",
            "mime_type": "application/json",
            "schema": IMPROVEMENT_SCHEMA,
        },
    )

    raw = (_extract_output_text(interaction) or "").strip()

    if raw.startswith("```"):
        raw = raw.strip("`").lstrip("json").strip()

    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise GeminiError(
            "Gemini returned an unreadable improvement response.",
            kind="parse",
        )

    alternatives = data.get("alternatives") or []
    if len(alternatives) != 3:
        raise GeminiError(
            "Gemini did not generate all three alternatives. Please try again.",
            kind="parse",
        )

    cleaned = []
    for item in alternatives:
        if not isinstance(item, dict):
            continue
        text_value = str(item.get("text", "")).strip()
        if not text_value:
            continue
        cleaned.append({
            "version": str(item.get("version", ""))[:100],
            "text": text_value,
            "changes": str(item.get("changes", ""))[:500],
        })

    if len(cleaned) != 3:
        raise GeminiError(
            "Gemini returned incomplete alternatives. Please try again.",
            kind="parse",
        )

    return {
        "alternatives": cleaned,
        "citation_suggestion": str(data.get("citation_suggestion", ""))[:1500],
        "important_note": str(data.get("important_note", ""))[:1000],
    }
