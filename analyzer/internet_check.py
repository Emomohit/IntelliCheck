"""Internet source-based plagiarism check.

Pipeline
1. Split the uploaded document into sentence-sized units.
2. Pick several distinctive excerpts and search for them with Gemini +
   Google Search grounding (real search tool; URLs come only from the API's
   citation metadata).
3. Fetch each discovered public page (robots.txt respected) and extract text.
4. Compare every document unit with the real source text using deterministic
   overlap measures (verbatim containment, word-trigram overlap, TF-IDF cosine).
5. Ask Gemini to classify the candidate pairs (exact / near-exact /
   paraphrased / not meaningful). Gemini can only confirm or downgrade what
   the text evidence supports; it can never add a match.
6. Compute a transparent percentage: each document unit is counted at most
   once, using its best match.

Document contents are never logged.
"""

import logging
import re
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import requests
from django.conf import settings

from . import gemini_service
from .gemini_service import CLASSIFICATIONS, GeminiError
from .similarity import ENGLISH_STOP_WORDS, TfidfVectorizer, cosine_similarity
from .web_sources import (
    RobotsCache, SkipSource, fetch_source, normalize_url, domain_of,
)

logger = logging.getLogger(__name__)

MIN_WORDS = 50
MAX_CHARS = 300_000
MIN_UNIT_WORDS = 6
MAX_GEMINI_PAIRS = 60
GEMINI_BATCH = 20

WORD_RE = re.compile(r"\w+(?:['’-]\w+)*", re.UNICODE)
SENTENCE_SPLIT_RE = re.compile(r'(?<=[.!?;])(?:["\'”’)\]]|\[\d+\])*\s+')
CITATION_MARKER_RE = re.compile(r'\[\s*(?:\d+|citation needed|note \d+)\s*\]', re.I)

LEVEL = {
    'not_meaningful': 0,
    'paraphrased_similarity': 1,
    'near_exact_match': 2,
    'exact_match': 3,
}
LEVEL_NAME = {v: k for k, v in LEVEL.items()}

NEAR_EXACT_TRIGRAM = 0.6
PARAPHRASE_COSINE = 0.42
MULTI_TOPIC_HOST_SUFFIXES = (
    'wikipedia.org',
    'wikibooks.org',
    'wikiversity.org',
    'arxiv.org',
    'developer.mozilla.org',
)


# ---------------------------------------------------------------- text utils

def tokenize(text):
    return WORD_RE.findall(text.lower())


def _trigrams(tokens):
    return {tuple(tokens[i:i + 3]) for i in range(len(tokens) - 2)}


def split_units(text, join_lines=True, min_words=MIN_UNIT_WORDS):
    """Split text into sentence-sized units.

    join_lines=True joins line breaks inside paragraphs (PDF/DOCX text);
    join_lines=False treats every line as a block (web page text).
    """
    text = (text or '').replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'(\w)-\n(\w)', r'\1\2', text)  # undo hyphenation
    blocks = re.split(r'\n\s*\n', text) if join_lines else text.split('\n')

    units = []
    for block in blocks:
        block = ' '.join(block.split())
        if not block:
            continue
        for sentence in SENTENCE_SPLIT_RE.split(block):
            sentence = sentence.strip()
            raw_words = sentence.split()
            # Very long "sentences" (lists, run-on PDF text) are chunked.
            chunks = [raw_words] if len(raw_words) <= 60 else [
                raw_words[i:i + 40] for i in range(0, len(raw_words), 40)
            ]
            for chunk in chunks:
                chunk_text = ' '.join(chunk)
                tokens = tokenize(chunk_text)
                if len(tokens) >= min_words:
                    units.append({'text': chunk_text, 'tokens': tokens})
    return units


def select_excerpts(units, count):
    """Pick distinctive excerpts spread across the document."""
    pool = [u for u in units if 10 <= len(u['tokens']) <= 60] or units
    if not pool:
        return []

    def score(unit):
        tokens = unit['tokens']
        raw_words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'-]*", unit['text'])
        proper = {w.lower() for idx, w in enumerate(raw_words) if (idx > 0 and w[0].isupper()) or (w.isupper() and len(w) >= 2)}
        rare = {t for t in tokens if (len(t) >= 6 or t in proper) and t not in ENGLISH_STOP_WORDS and not t.isdigit()}
        return len(rare) / len(tokens) + min(len(tokens), 28) / 28

    count = max(1, min(count, len(pool)))
    size = len(pool) / count
    excerpts, seen = [], set()
    for i in range(count):
        segment = pool[int(i * size): int((i + 1) * size)] or pool[-1:]
        best = max(segment, key=score)
        text = ' '.join(best['text'].split()[:32])
        key = ' '.join(tokenize(text))
        if key not in seen:
            seen.add(key)
            excerpts.append(text)
    return excerpts


# ---------------------------------------------------------- risk highlighting

def build_document_highlights(text, matches):
    """Build highlighted segments while preserving original document text.

    Handles PDF line breaks, repeated whitespace, and words split across
    lines with hyphens. Unmatched text is never labelled as original.
    """
    text = text or ''
    if not text:
        return []

    normalized_chars = []
    offsets = []
    i = 0
    previous_space = True

    while i < len(text):
        char = text[i]

        if (
            char == '-'
            and i + 1 < len(text)
            and text[i + 1] in '\r\n'
            and i > 0
            and i + 2 < len(text)
            and text[i - 1].isalnum()
        ):
            j = i + 1
            while j < len(text) and text[j] in '\r\n':
                j += 1
            if j < len(text) and text[j].isalnum():
                i = j
                continue

        if char == '\u00ad':
            i += 1
            continue

        if char.isspace():
            if normalized_chars and not previous_space:
                normalized_chars.append(' ')
                offsets.append(i)
            previous_space = True
        else:
            for normalized_char in char.lower():
                normalized_chars.append(normalized_char)
                offsets.append(i)
            previous_space = False

        i += 1

    if normalized_chars and normalized_chars[-1] == ' ':
        normalized_chars.pop()
        offsets.pop()

    normalized_text = ''.join(normalized_chars)
    spans = []

    for match in matches:
        excerpt = ' '.join(
            str(match.get('document_excerpt') or '')
            .replace('\u00ad', '')
            .lower()
            .split()
        )
        if not excerpt:
            continue

        excerpt = re.sub(r'(?<=\w)-\s+(?=\w)', '', excerpt)
        position = normalized_text.find(excerpt)
        if position == -1:
            logger.debug("Could not locate a matching excerpt in the original document.")
            continue

        end_position = position + len(excerpt)
        if end_position > len(offsets):
            continue

        original_start = offsets[position]
        original_end = offsets[end_position - 1] + 1
        if original_end <= original_start:
            continue

        spans.append({
            'start': original_start,
            'end': original_end,
            'classification': match.get('classification', ''),
            'title': match.get('title', ''),
            'url': match.get('url', ''),
            'explanation': match.get('explanation', ''),
        })

    spans.sort(key=lambda item: (item['start'], -(item['end'] - item['start'])))

    segments = []
    cursor = 0
    for span in spans:
        if span['start'] < cursor:
            continue
        if span['start'] > cursor:
            segments.append({
                'text': text[cursor:span['start']],
                'classification': 'unmatched',
            })
        segments.append({
            'text': text[span['start']:span['end']],
            'classification': span['classification'],
            'title': span['title'],
            'url': span['url'],
            'explanation': span['explanation'],
        })
        cursor = span['end']

    if cursor < len(text):
        segments.append({
            'text': text[cursor:],
            'classification': 'unmatched',
        })

    return segments


# ------------------------------------------------------------------ matching

def _index_source_units(src_units):
    """Precompute trigram sets and an inverted index for fast evidence lookup."""
    unit_tri = [_trigrams(u['tokens']) for u in src_units]
    index = defaultdict(set)
    for j, tri in enumerate(unit_tri):
        for t in tri:
            index[t].add(j)
    return unit_tri, index


def _best_evidence(doc_tokens, src_units, unit_tri, index):
    """Return (source text, trigram containment) of the best-matching window
    of 1-3 consecutive source units."""
    doc_tri = _trigrams(doc_tokens)
    if not doc_tri:
        return '', 0.0
    hits = Counter()
    for t in doc_tri:
        for j in index.get(t, ()):
            hits[j] += 1
    best_text, best_score = '', 0.0
    starts = set()
    for j, _ in hits.most_common(10):
        starts.update(k for k in (j - 2, j - 1, j) if k >= 0)
    for j in sorted(starts):
        for span in (1, 2, 3):
            if j + span > len(src_units):
                break
            tri = set().union(*unit_tri[j:j + span])
            score = len(doc_tri & tri) / len(doc_tri)
            if score > best_score + 1e-9:
                best_text = ' '.join(u['text'] for u in src_units[j:j + span])
                best_score = score
    return best_text, best_score


def match_source(doc_units, source):
    """Find candidate matches between document units and one source.

    Returns {doc_index: candidate}. Every candidate carries the verbatim
    source text used as evidence.
    """
    cleaned_source_text = CITATION_MARKER_RE.sub('', source['text'])
    src_units = split_units(cleaned_source_text, join_lines=False, min_words=4)
    if not src_units:
        return {}

    src_tokens = tokenize(cleaned_source_text)
    src_joined = ' ' + ' '.join(src_tokens) + ' '
    src_tri = _trigrams(src_tokens)
    unit_tri, tri_index = _index_source_units(src_units)

    candidates = {}
    needs_cosine = []

    for i, unit in enumerate(doc_units):
        tokens = unit['tokens']
        if ' ' + ' '.join(tokens) + ' ' in src_joined:
            level, score = LEVEL['exact_match'], 1.0
        else:
            tri = _trigrams(tokens)
            containment = len(tri & src_tri) / len(tri) if tri else 0.0
            if containment >= NEAR_EXACT_TRIGRAM:
                level, score = LEVEL['near_exact_match'], containment
            else:
                needs_cosine.append(i)
                continue
        evidence, evidence_score = _best_evidence(tokens, src_units, unit_tri, tri_index)
        if level == LEVEL['near_exact_match']:
            # Overlap scattered across the page is not a near-exact passage match.
            score = evidence_score
            if evidence_score < NEAR_EXACT_TRIGRAM:
                level = LEVEL['paraphrased_similarity']
        if evidence:
            candidates[i] = {'level': level, 'score': score, 'source_text': evidence}

    if needs_cosine:
        src_content_sets = [
            {t for t in u['tokens'] if t not in ENGLISH_STOP_WORDS and len(t) >= 2}
            for u in src_units
        ]
        try:
            vectorizer = TfidfVectorizer(stop_words='english', ngram_range=(1, 2), sublinear_tf=True)
            matrix = vectorizer.fit_transform(
                [doc_units[i]['text'] for i in needs_cosine] + [u['text'] for u in src_units]
            )
            sims = cosine_similarity(matrix[:len(needs_cosine)], matrix[len(needs_cosine):])
        except ValueError:
            sims = None

        for row, i in enumerate(needs_cosine):
            doc_content = {t for t in doc_units[i]['tokens'] if t not in ENGLISH_STOP_WORDS and len(t) >= 2}
            best_j = -1
            best_score = 0.0
            if sims is not None:
                best_j = int(sims[row].argmax())
                best_score = float(sims[row][best_j])

            if best_score < PARAPHRASE_COSINE and len(doc_content) >= 5:
                # Fallback for long topic-dense pages where IDF dampens core domain terms.
                best_containment = 0.0
                best_cj = -1
                for j, s_set in enumerate(src_content_sets):
                    if not s_set:
                        continue
                    shared = len(doc_content & s_set)
                    if shared >= 5:
                        cont = shared / len(doc_content)
                        if cont > best_containment:
                            best_containment = cont
                            best_cj = j
                if best_containment >= 0.50 and best_cj >= 0:
                    candidates[i] = {
                        'level': LEVEL['paraphrased_similarity'],
                        'score': best_containment,
                        'source_text': src_units[best_cj]['text'],
                    }
                    continue

            if best_j >= 0 and best_score >= PARAPHRASE_COSINE:
                shared_count = len(doc_content & src_content_sets[best_j]) if doc_content else 0
                if best_score >= 0.50 or shared_count >= 4:
                    candidates[i] = {
                        'level': LEVEL['paraphrased_similarity'],
                        'score': best_score,
                        'source_text': src_units[best_j]['text'],
                    }
    return candidates


# --------------------------------------------------------------- pipeline

FATAL_DISCOVERY_KINDS = {
    'missing_key', 'invalid_key', 'sdk_missing', 'model_not_found', 'invalid_cse_key',
}


def _discover_sources(excerpts, client):
    """Discover candidate source URLs for selected excerpts.

    Probes the first excerpt first so that if Google Search grounding is
    unavailable on the user's Gemini tier, remaining excerpts immediately use
    the active fallback provider instead of repeating failed grounding calls.
    Returns (urls, queries, errors, provider).
    """
    url_counts, url_titles, queries, errors = Counter(), {}, [], []
    if not excerpts:
        return [], [], [], 'gemini_grounding'

    provider = None
    per_excerpt_urls = [[] for _ in excerpts]
    remaining = list(enumerate(excerpts[1:], start=1))
    try:
        first = gemini_service.search_sources_for_excerpt(excerpts[0], client=client)
        provider = first.get('provider')
        queries.extend(first.get('queries') or [])
        for item in (first.get('urls') or []):
            url_counts[item['url']] += 1
            url_titles.setdefault(item['url'], item['title'])
            per_excerpt_urls[0].append(item['url'])
    except GeminiError as exc:
        if exc.kind in FATAL_DISCOVERY_KINDS:
            raise
        errors.append(exc)

    def run(excerpt):
        return gemini_service.search_sources_for_excerpt(
            excerpt, client=client, provider_override=provider
        )

    if remaining:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [(idx, pool.submit(run, ex)) for idx, ex in remaining]
            for idx, future in futures:
                try:
                    found = future.result()
                except GeminiError as exc:
                    errors.append(exc)
                    continue
                if provider is None:
                    provider = found.get('provider')
                queries.extend(found.get('queries') or [])
                for item in (found.get('urls') or []):
                    url_counts[item['url']] += 1
                    url_titles.setdefault(item['url'], item['title'])
                    per_excerpt_urls[idx].append(item['url'])

    # Prioritize URLs discovered across multiple excerpts, then interleave round-robin
    # across all excerpts so later sections of a document are never starved.
    ordered_urls = [u for u, count in url_counts.most_common() if count > 1]
    seen_ordered = set(ordered_urls)
    max_len = max((len(lst) for lst in per_excerpt_urls), default=0)
    for rank in range(max_len):
        for lst in per_excerpt_urls:
            if rank < len(lst):
                u = lst[rank]
                if u not in seen_ordered:
                    seen_ordered.add(u)
                    ordered_urls.append(u)

    ordered = [{'url': u, 'title': url_titles[u]} for u in ordered_urls]
    return ordered, queries, errors, (provider or 'gemini_grounding')


def _per_domain_limit(domain, total_limit):
    host = (domain or '').lower()
    if any(host == s or host.endswith('.' + s) for s in MULTI_TOPIC_HOST_SUFFIXES):
        return max(6, total_limit)
    return 3


def _fetch_sources(urls):
    """Fetch discovered pages politely. Returns (sources, skipped)."""
    robots_session = requests.Session()
    robots = RobotsCache(robots_session, settings.SOURCE_FETCH_TIMEOUT_SECONDS)

    def run(item):
        with requests.Session() as session:
            return fetch_source(item['url'], session=session, robots=robots)

    sources, skipped, seen, per_domain = [], [], set(), Counter()
    limit = settings.INTERNET_CHECK_MAX_SOURCES
    candidates = urls[: limit * 4]
    deadline = time.monotonic() + 24.0

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [(item, pool.submit(run, item)) for item in candidates]
        for item, future in futures:
            if len(sources) >= limit:
                future.cancel()
                continue
            remaining = max(0.5, deadline - time.monotonic())
            if remaining <= 0.5:
                future.cancel()
                continue
            try:
                page = future.result(timeout=remaining)
            except SkipSource as exc:
                skipped.append({'title': item.get('title') or '', 'reason': str(exc)})
                continue
            except Exception as exc:  # never let one site break the check
                logger.warning("Source fetch failed: %s", type(exc).__name__)
                skipped.append({'title': item.get('title') or '', 'reason': 'website unavailable'})
                continue
            key = normalize_url(page['final_url'])
            if key in seen or per_domain[page['domain']] >= _per_domain_limit(page['domain'], limit) or len(sources) >= limit:
                continue
            seen.add(key)
            per_domain[page['domain']] += 1
            sources.append(page)
    robots_session.close()
    return sources, skipped


def _classify(best, doc_units, sources, client, warnings):
    """Apply Gemini classification to the best candidate of each document unit."""
    ordered = sorted(best.items(), key=lambda kv: (-kv[1]['level'], -kv[1]['score']))
    for_ai = ordered[:MAX_GEMINI_PAIRS]
    ai_results, ai_used = {}, False

    if for_ai:
        try:
            for start in range(0, len(for_ai), GEMINI_BATCH):
                batch = for_ai[start:start + GEMINI_BATCH]
                pairs = [
                    {
                        'id': idx,
                        'document_text': doc_units[idx]['text'][:1200],
                        'source_text': cand['source_text'][:1500],
                    }
                    for idx, cand in batch
                ]
                ai_results.update(gemini_service.classify_matches(pairs, client=client))
            ai_used = True
        except GeminiError as exc:
            warnings.append(
                "AI classification was unavailable (" + exc.user_message + "). "
                "Exact and near-exact matches were classified by text-overlap rules only; "
                "possible paraphrases were not counted."
            )
            ai_results = {}

    if len(ordered) > MAX_GEMINI_PAIRS:
        warnings.append(
            f"Only the strongest {MAX_GEMINI_PAIRS} candidate passages were reviewed by AI; "
            "remaining verbatim/near-verbatim passages were classified by text-overlap rules."
        )

    matches = []
    for idx, cand in ordered:
        algo_level = cand['level']
        ai = ai_results.get(idx)
        if ai:
            level = min(LEVEL[ai['classification']], algo_level)
            confidence = ai['confidence']
            explanation = ai['explanation']
            method = 'ai'
            if level < LEVEL[ai['classification']]:
                explanation += " (Capped by measured text overlap.)"
        else:
            # Rule-based fallback: paraphrases need AI confirmation.
            if algo_level < LEVEL['near_exact_match']:
                continue
            level = algo_level
            confidence = round(cand['score'], 2)
            explanation = (
                "Document text appears verbatim in the source." if level == LEVEL['exact_match']
                else f"{round(cand['score'] * 100)}% of the passage's word sequences appear in the source."
            )
            method = 'rules'

        if level == LEVEL['not_meaningful']:
            continue

        source = sources[cand['source_index']]
        classification = LEVEL_NAME[level]
        matches.append({
            'document_excerpt': doc_units[idx]['text'],
            'source_excerpt': cand['source_text'][:1500],
            'url': source['final_url'],
            'title': source['title'],
            'domain': source['domain'],
            'classification': classification,
            'classification_label': CLASSIFICATIONS[classification],
            'confidence': round(confidence * 100),
            'overlap': round(cand['score'] * 100),
            'explanation': explanation,
            'words': len(doc_units[idx]['tokens']),
            'method': method,
            '_index': idx,
        })
    matches.sort(key=lambda m: m['_index'])
    for m in matches:
        m.pop('_index')
    return matches, ai_used


def run_internet_check(text, filename):
    text = text or ''
    all_tokens = tokenize(text)
    total_words = len(all_tokens)

    if not text.strip():
        raise ValueError("The document contains no readable text.")
    if total_words < MIN_WORDS:
        raise ValueError(
            f"The document is too short for an internet check (at least {MIN_WORDS} words are needed)."
        )
    if len(text) > MAX_CHARS:
        raise ValueError(
            "The document is too long for an internet check. Please split it into smaller parts "
            f"(maximum about {MAX_CHARS // 1000}k characters)."
        )

    doc_units = split_units(text, join_lines=True)
    if not doc_units:
        raise ValueError("The document does not contain enough complete sentences to check.")

    client = gemini_service._get_client()  # raises a clear error if not configured
    warnings = []

    excerpts = select_excerpts(doc_units, settings.INTERNET_CHECK_MAX_EXCERPTS)
    urls, queries, search_errors, search_provider = _discover_sources(excerpts, client)
    if search_errors and len(search_errors) == len(excerpts):
        raise search_errors[0]
    if search_errors:
        warnings.append(
            f"{len(search_errors)} of {len(excerpts)} web searches failed; results may be incomplete."
        )
    if search_provider == 'public_apis':
        warnings.append(
            "Google Search grounding is unavailable on your current Gemini API plan (and Google "
            "Programmable Search is not configured), so this scan searched public Wikipedia, "
            "Wikibooks, arXiv, MDN, and OpenAlex sources instead of the full Google web index."
        )

    sources, skipped = _fetch_sources(urls)

    # Best candidate per document unit across all sources (no double counting).
    best = {}
    for s_index, source in enumerate(sources):
        for idx, cand in match_source(doc_units, source).items():
            cand['source_index'] = s_index
            current = best.get(idx)
            if current is None or (cand['level'], cand['score']) > (current['level'], current['score']):
                best[idx] = cand

    matches, ai_used = _classify(best, doc_units, sources, client, warnings)
    document_highlights = build_document_highlights(text, matches)

    exact_words = sum(m['words'] for m in matches if m['classification'] == 'exact_match')
    near_words = sum(m['words'] for m in matches if m['classification'] == 'near_exact_match')
    para_words = sum(m['words'] for m in matches if m['classification'] == 'paraphrased_similarity')
    matched_words = exact_words + near_words

    def pct(n):
        return round(min(100.0, n * 100.0 / total_words), 1) if total_words else 0.0

    per_source = defaultdict(lambda: {'matched_words': 0, 'match_count': 0})
    for m in matches:
        per_source[m['url']]['matched_words'] += m['words']
        per_source[m['url']]['match_count'] += 1

    matching_sources = []
    checked_sources = []
    for s in sources:
        entry = {'title': s['title'], 'url': s['final_url'], 'domain': s['domain']}
        checked_sources.append(entry)
        if s['final_url'] in per_source:
            matching_sources.append({**entry, **per_source[s['final_url']]})
    matching_sources.sort(key=lambda s: -s['matched_words'])

    return {
        'filename': filename,
        'checked_at': datetime.now().strftime('%d-%m-%Y %H:%M'),
        'model': settings.GEMINI_MODEL,
        'total_words': total_words,
        'exact_words': exact_words,
        'near_exact_words': near_words,
        'matched_words': matched_words,
        'paraphrased_words': para_words,
        'exact_percentage': pct(matched_words),
        'paraphrased_percentage': pct(para_words),
        'estimated_percentage': pct(matched_words + para_words),
        'excerpts_searched': len(excerpts),
        'search_queries': queries[:30],
        'sources_discovered': len(urls),
        'sources_checked': checked_sources,
        'sources_skipped': skipped,
        'matching_sources': matching_sources,
        'matches': matches,
        'document_highlights': document_highlights,
        'ai_classification_used': ai_used,
        'search_provider': search_provider,
        'warnings': warnings,
    }
