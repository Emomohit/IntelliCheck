"""Smart Academic Source Recommendation using the free OpenAlex / Crossref APIs."""
import logging
import re
from collections import Counter

import requests

logger = logging.getLogger(__name__)

OPENALEX_URL = 'https://api.openalex.org/works'
CROSSREF_URL = 'https://api.crossref.org/works'
HEADERS = {'User-Agent': 'IntelliCheck/1.0 (mailto:intellicheck@example.com)'}

STOPWORDS = set("""
a about above after again against all also am an and any are as at be because been before being below between both
but by can could did do does doing down during each few for from further had has have having he her here hers him his
how i if in into is it its just may me more most my no nor not now of off on once only or other our out over own same
she should so some such than that the their them then there these they this those through to too under until up very
was we were what when where which while who whom why will with would you your use used using based however thus
therefore also within among can new one two many much may paper study results result figure table et al
""".split())


def extract_keywords(text, limit=8):
    """Return top keywords/bigrams by frequency (simple, dependency-free)."""
    words = [w for w in re.findall(r"[a-zA-Z][a-zA-Z\-]{3,}", (text or '').lower())
             if w not in STOPWORDS]
    uni = Counter(words)
    bi = Counter(f'{a} {b}' for a, b in zip(words, words[1:]))
    ranked = [k for k, c in bi.most_common(limit) if c >= 2]
    for k, _ in uni.most_common(limit * 2):
        if len(ranked) >= limit:
            break
        if not any(k in r for r in ranked):
            ranked.append(k)
    return ranked[:limit]


def _abstract(inv):
    if not inv:
        return ''
    pos = {}
    for word, idxs in inv.items():
        for i in idxs:
            pos[i] = word
    return ' '.join(pos[i] for i in sorted(pos))[:400]


def _apa(authors, year, title, venue):
    names = ', '.join(authors[:3]) + (' et al.' if len(authors) > 3 else '')
    return f"{names or 'Unknown'} ({year or 'n.d.'}). {title}. {venue}".strip().rstrip('.') + '.'


def _openalex(query, limit):
    r = requests.get(OPENALEX_URL, headers=HEADERS, timeout=15, params={
        'search': query, 'per-page': limit, 'filter': 'type:article,has_abstract:true',
    })
    r.raise_for_status()
    out = []
    for w in r.json().get('results', []):
        authors = [a['author']['display_name'] for a in w.get('authorships', [])
                   if a.get('author')]
        loc = (w.get('primary_location') or {}).get('source') or {}
        venue = loc.get('display_name') or ''
        title = w.get('display_name') or w.get('title') or ''
        year = w.get('publication_year')
        out.append({
            'title': title, 'authors': authors[:6], 'year': year, 'venue': venue,
            'cited_by': w.get('cited_by_count', 0),
            'url': w.get('doi') or w.get('id'),
            'abstract': _abstract(w.get('abstract_inverted_index')),
            'citation': _apa(authors, year, title, venue),
            'source': 'OpenAlex',
        })
    return out


def _crossref(query, limit):
    r = requests.get(CROSSREF_URL, headers=HEADERS, timeout=15, params={
        'query.bibliographic': query, 'rows': limit,
    })
    r.raise_for_status()
    out = []
    for w in r.json().get('message', {}).get('items', []):
        title = (w.get('title') or [''])[0]
        if not title:
            continue
        authors = [f"{a.get('given', '')} {a.get('family', '')}".strip()
                   for a in w.get('author', [])]
        issued = (w.get('issued', {}).get('date-parts') or [[None]])[0][0]
        venue = (w.get('container-title') or [''])[0]
        out.append({
            'title': title, 'authors': authors[:6], 'year': issued, 'venue': venue,
            'cited_by': w.get('is-referenced-by-count', 0),
            'url': w.get('URL'), 'abstract': '',
            'citation': _apa(authors, issued, title, venue), 'source': 'Crossref',
        })
    return out


def recommend_sources(text, limit=10):
    """Return (keywords, papers, error). Never raises."""
    keywords = extract_keywords(text)
    if not keywords:
        return keywords, [], 'Not enough meaningful text to extract topics.'
    query = ' '.join(keywords[:5])
    papers, error = [], None
    for provider in ('_openalex', '_crossref'):
        fn = globals()[provider]
        try:
            papers = fn(query, limit)
            if papers:
                break
        except Exception as exc:  # network / API failure -> try next provider
            logger.warning('%s lookup failed: %s', provider, exc)
            error = 'Academic databases are temporarily unreachable. Please try again.'
    if papers:
        error = None
    papers.sort(key=lambda p: p.get('cited_by') or 0, reverse=True)
    return keywords, papers[:limit], error
