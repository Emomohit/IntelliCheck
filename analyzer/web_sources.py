"""Polite, safe retrieval of public source pages for the internet check.

- Only http/https URLs that resolve to public IP addresses are fetched
  (never localhost, private networks or this server itself).
- robots.txt is checked for every page fetched.
- Login pages, access-restricted responses (401/403/451), and paywalled
  content are skipped; nothing is fetched with credentials.
- Request timeouts, size limits, a per-domain limit and a small worker pool
  keep the load on websites low.
"""

import ipaddress
import logging
import re
import socket
import threading
from io import BytesIO
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode
from urllib.robotparser import RobotFileParser

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

USER_AGENT = "IntelliCheckBot/1.0 (plagiarism checker; respects robots.txt)"
ROBOTS_AGENT = "IntelliCheckBot"
MAX_PAGE_BYTES = 3 * 1024 * 1024
MAX_REDIRECTS = 5

# Google Search grounding returns redirect links on this host; we only follow
# the redirect to the real page and never fetch content from it.
GROUNDING_REDIRECT_HOSTS = {"vertexaisearch.cloud.google.com"}

# Result types that are not useful as plagiarism sources.
EXCLUDED_HOST_SUFFIXES = (
    "google.com", "googleusercontent.com", "gstatic.com", "bing.com",
    "duckduckgo.com", "youtube.com", "youtu.be", "facebook.com", "instagram.com",
    "tiktok.com", "x.com", "twitter.com", "linkedin.com", "pinterest.com",
)

TRACKING_PARAMS = re.compile(r'^(utm_|fbclid$|gclid$|mc_eid$|ref$|ref_src$)', re.I)

BLOCK_TAGS = (
    'p', 'div', 'section', 'article', 'li', 'ul', 'ol', 'br', 'tr', 'td', 'th',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'pre', 'dd', 'dt', 'figcaption',
)
REMOVE_TAGS = (
    'script', 'style', 'noscript', 'nav', 'header', 'footer', 'aside', 'form',
    'svg', 'iframe', 'button', 'select', 'template',
)


class SkipSource(Exception):
    """Raised when a source must not or cannot be used."""


def _local_hosts():
    hosts = {'localhost', '127.0.0.1', '0.0.0.0', '::1', 'testserver'}
    hosts.update(h.lower().lstrip('.') for h in getattr(settings, 'ALLOWED_HOSTS', []) if h and h != '*')
    return hosts


def normalize_url(url):
    """Canonical form used for deduplication."""
    parts = urlsplit(url.strip())
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not TRACKING_PARAMS.match(k)])
    path = parts.path or '/'
    if len(path) > 1 and path.endswith('/'):
        path = path[:-1]
    netloc = parts.netloc.lower()
    if netloc.startswith('www.'):
        netloc = netloc[4:]
    return urlunsplit((parts.scheme.lower(), netloc, path, query, ''))


def domain_of(url):
    host = (urlsplit(url).hostname or '').lower()
    return host[4:] if host.startswith('www.') else host


def is_excluded_host(host):
    host = (host or '').lower()
    if host in _local_hosts():
        return True
    return any(host == s or host.endswith('.' + s) for s in EXCLUDED_HOST_SUFFIXES)


def check_public_url(url):
    """Raise SkipSource unless url is http(s) and resolves only to public IPs."""
    parts = urlsplit(url)
    if parts.scheme not in ('http', 'https'):
        raise SkipSource("unsupported URL scheme")
    host = (parts.hostname or '').lower()
    if not host or host in _local_hosts():
        raise SkipSource("local address")
    if parts.username or parts.password:
        raise SkipSource("URL contains credentials")
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == 'https' else 80))
    except socket.gaierror:
        raise SkipSource("domain could not be resolved")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split('%')[0])
        mapped = getattr(ip, 'ipv4_mapped', None)
        if not ip.is_global or (mapped is not None and not mapped.is_global):
            raise SkipSource("non-public address")


class RobotsCache:
    def __init__(self, session, timeout):
        self.session = session
        self.timeout = timeout
        self._cache = {}
        self._guard = threading.Lock()
        self._base_locks = {}

    def _lock_for(self, base):
        with self._guard:
            lock = self._base_locks.get(base)
            if lock is None:
                lock = threading.Lock()
                self._base_locks[base] = lock
            return lock

    def allowed(self, url):
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        with self._lock_for(base):
            parser = self._cache.get(base)
            if parser is None:
                parser = RobotFileParser()
                robots_url = base + "/robots.txt"
                try:
                    resp = None
                    for _ in range(3):
                        check_public_url(robots_url)
                        resp = self.session.get(
                            robots_url, timeout=self.timeout, allow_redirects=False,
                            headers={'User-Agent': USER_AGENT},
                        )
                        if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get('Location'):
                            robots_url = urljoin(robots_url, resp.headers['Location'])
                            resp.close()
                            resp = None
                            continue
                        break
                    if resp is None:
                        parser.disallow_all = True
                    elif resp.status_code in (401, 403, 429) or resp.status_code >= 500:
                        parser.disallow_all = True
                    elif resp.status_code >= 400:
                        parser.allow_all = True  # no robots.txt
                    else:
                        parser.parse(resp.text[:500_000].splitlines())
                except (requests.RequestException, SkipSource):
                    parser.disallow_all = True
                finally:
                    if resp is not None:
                        resp.close()
                self._cache[base] = parser
            return parser.can_fetch(ROBOTS_AGENT, url)


def resolve_grounding_redirect(session, url, timeout):
    """Return the destination of a grounding redirect URL without fetching content."""
    host = (urlsplit(url).hostname or '').lower()
    if host not in GROUNDING_REDIRECT_HOSTS:
        return url
    try:
        resp = session.get(url, allow_redirects=False, timeout=timeout,
                           headers={'User-Agent': USER_AGENT}, stream=True)
        resp.close()
    except requests.RequestException:
        raise SkipSource("source link could not be resolved")
    location = resp.headers.get('Location')
    if resp.status_code in (301, 302, 303, 307, 308) and location:
        return urljoin(url, location)
    raise SkipSource("source link could not be resolved")


def _html_to_text(raw, encoding):
    from lxml import html as lxml_html
    from lxml.etree import ParserError

    try:
        doc = lxml_html.document_fromstring(raw, parser=lxml_html.HTMLParser(encoding=encoding))
    except (ParserError, ValueError):
        raise SkipSource("page could not be parsed")

    if doc.xpath('//input[@type="password"]'):
        raise SkipSource("login-protected page")

    title = ' '.join((doc.findtext('.//title') or '').split())[:300]

    for bad in doc.xpath('|'.join(f'//{t}' for t in REMOVE_TAGS)):
        bad.drop_tree()
    for el in doc.iter(*BLOCK_TAGS):
        el.tail = '\n' + (el.tail or '')
    text = doc.text_content()
    text = re.sub(r'[ \t\r\f\v]+', ' ', text)
    text = re.sub(r'\n\s*', '\n', text)
    return title, text.strip()


def _pdf_to_text(raw):
    import pymupdf
    try:
        pdf = pymupdf.open(stream=raw, filetype='pdf')
    except Exception:
        raise SkipSource("PDF could not be read")
    try:
        if pdf.needs_pass:
            raise SkipSource("password-protected PDF")
        title = (pdf.metadata or {}).get('title') or ''
        text = '\n'.join(page.get_text() for page in pdf)
    finally:
        pdf.close()
    return title[:300], text


def fetch_source(url, session=None, robots=None):
    """Fetch a public page and return {"url", "final_url", "title", "domain", "text"}.

    Raises SkipSource with a short reason when the page cannot be used.
    """
    timeout = settings.SOURCE_FETCH_TIMEOUT_SECONDS
    session = session or requests.Session()
    robots = robots or RobotsCache(session, timeout)

    current = resolve_grounding_redirect(session, url, timeout)

    for _ in range(MAX_REDIRECTS + 1):
        host = (urlsplit(current).hostname or '').lower()
        if is_excluded_host(host):
            raise SkipSource("excluded or irrelevant website")
        check_public_url(current)
        if not robots.allowed(current):
            raise SkipSource("blocked by robots.txt")

        try:
            resp = session.get(
                current, timeout=(5, timeout), allow_redirects=False, stream=True,
                headers={
                    'User-Agent': USER_AGENT,
                    'Accept': 'text/html,application/xhtml+xml,text/plain,application/pdf;q=0.8',
                },
            )
        except requests.Timeout:
            raise SkipSource("website timed out")
        except requests.RequestException:
            raise SkipSource("website unavailable")

        if resp.status_code in (301, 302, 303, 307, 308) and resp.headers.get('Location'):
            resp.close()
            current = urljoin(current, resp.headers['Location'])
            continue

        try:
            if resp.status_code in (401, 402, 403, 407, 451):
                raise SkipSource("access restricted")
            if resp.status_code == 429:
                raise SkipSource("website rate limit")
            if resp.status_code != 200:
                raise SkipSource(f"website returned HTTP {resp.status_code}")

            ctype = (resp.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            if ctype not in ('text/html', 'application/xhtml+xml', 'text/plain', 'application/pdf'):
                raise SkipSource("unsupported content type")

            buf = BytesIO()
            for chunk in resp.iter_content(65536):
                buf.write(chunk)
                if buf.tell() > MAX_PAGE_BYTES:
                    raise SkipSource("page too large")
            raw = buf.getvalue()
        finally:
            resp.close()

        if ctype == 'application/pdf':
            title, text = _pdf_to_text(raw)
        else:
            # Only trust an explicit charset; otherwise let the parser detect it.
            match = re.search(r'charset=([\w.:-]+)', resp.headers.get('Content-Type') or '', re.I)
            charset = match.group(1) if match else None
            if ctype == 'text/plain':
                try:
                    title, text = '', raw.decode(charset or 'utf-8', errors='ignore')
                except LookupError:
                    title, text = '', raw.decode('utf-8', errors='ignore')
            else:
                try:
                    title, text = _html_to_text(raw, charset)
                except LookupError:
                    title, text = _html_to_text(raw, None)

        if len(text.split()) < 30:
            raise SkipSource("not enough readable text")

        return {
            'url': url,
            'final_url': current,
            'title': title or domain_of(current),
            'domain': domain_of(current),
            'text': text[:400_000],
        }

    raise SkipSource("too many redirects")
