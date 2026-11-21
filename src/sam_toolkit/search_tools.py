"""Web search through Ollama's hosted Web Search API (standard library only).

Fail-closed by design: no network request is made unless EVERY gate passes:

1. LIVE_SEARCH_RELEASED is True (a code lock; it stays False until Phase 3C review).
2. SAM_TOOLKIT_ALLOW_LIVE_SEARCH=1 (operator opts in to live searches).
3. SAM_TOOLKIT_CONFIRM_FREE_TIER_ONLY=1 (operator acknowledges they verified the
   account is free-only; this is an acknowledgement, not proof it cannot bill).
4. OLLAMA_API_KEY is set (read from the environment, never from source files).

No flag in this module can guarantee zero charges: billing is controlled by the
provider account, not by this code. The local rate limit only caps request count.
"""
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from typing import TypedDict
from urllib.parse import urlsplit
from .errors import SamToolkitError

PROVIDER = "ollama"
OLLAMA_WEB_SEARCH_URL = "https://ollama.com/api/web_search"  # fixed; never read from config

# Phase 3C lock: live requests are impossible while this is False, whatever the environment says.
LIVE_SEARCH_RELEASED = False

API_KEY_ENV = "OLLAMA_API_KEY"
ALLOW_LIVE_ENV = "SAM_TOOLKIT_ALLOW_LIVE_SEARCH"
FREE_TIER_ENV = "SAM_TOOLKIT_CONFIRM_FREE_TIER_ONLY"

MAX_QUERY_CHARS = 400
MAX_RESULTS_LIMIT = 10  # Ollama documents max_results as "default 5, max 10"
MAX_TITLE_CHARS = 300
MAX_SNIPPET_CHARS = 1_000
MAX_URL_CHARS = 2_048
MAX_RESPONSE_BYTES = 1_000_000
TIMEOUT_SECONDS = 10.0  # per socket operation (connect, each read), not a total deadline
RATE_LIMIT_CALLS = 10
RATE_LIMIT_WINDOW_SECONDS = 60.0

_NO_REQUEST = "no request was sent"
_recent_calls: deque[float] = deque()
_rate_lock = threading.Lock()


class WebSearchHit(TypedDict):
    title: str
    url: str
    snippet: str


class WebSearchResult(TypedDict):
    query: str
    provider: str
    results: list[WebSearchHit]


def web_search(query: str, max_results: int = 5) -> WebSearchResult:
    """Search the web via Ollama's hosted API. Results are untrusted third-party text.

    Raises SamToolkitError for invalid input, missing authorization or configuration
    (before any network activity), and for provider or network failures. Failed
    requests are never retried automatically.
    """
    clean_query = _validate_query(query)
    _validate_max_results(max_results)
    api_key = _require_live_search_authorized()
    _check_rate_limit()
    payload = _fetch_json(_build_request(clean_query, max_results, api_key))
    return {"query": clean_query, "provider": PROVIDER, "results": _parse_results(payload, max_results)}


def _validate_query(query: object) -> str:
    if not isinstance(query, str):
        raise SamToolkitError("Search query must be a string")
    clean = query.strip()
    if not clean:
        raise SamToolkitError("Search query must not be empty")
    if len(clean) > MAX_QUERY_CHARS:
        raise SamToolkitError(f"Search query is too long (limit {MAX_QUERY_CHARS} characters)")
    if not clean.isprintable():
        raise SamToolkitError("Search query must not contain control characters")
    return clean


def _validate_max_results(max_results: object) -> None:
    if type(max_results) is not int or not 1 <= max_results <= MAX_RESULTS_LIMIT:
        raise SamToolkitError(f"max_results must be an integer from 1 to {MAX_RESULTS_LIMIT}")


def _require_live_search_authorized() -> str:
    """Check every gate and return the API key. Never touches the network."""
    if not LIVE_SEARCH_RELEASED:
        raise SamToolkitError(f"Live web search is locked in this version pending Phase 3C review; {_NO_REQUEST}")
    if os.environ.get(ALLOW_LIVE_ENV) != "1":
        raise SamToolkitError(f"Live web search is disabled (set {ALLOW_LIVE_ENV}=1 to allow it); {_NO_REQUEST}")
    if os.environ.get(FREE_TIER_ENV) != "1":
        raise SamToolkitError(
            f"Live web search requires {FREE_TIER_ENV}=1 after you verify the account is free-only; {_NO_REQUEST}"
        )
    api_key = os.environ.get(API_KEY_ENV, "").strip()
    if not api_key:
        raise SamToolkitError(f"Web search is not configured ({API_KEY_ENV} is not set); {_NO_REQUEST}")
    if not api_key.isascii() or not api_key.isprintable() or " " in api_key:
        raise SamToolkitError(f"{API_KEY_ENV} contains invalid characters; {_NO_REQUEST}")
    return api_key


def _check_rate_limit() -> None:
    """Supplementary runaway protection for this process. It is not a billing control."""
    now = time.monotonic()
    with _rate_lock:
        while _recent_calls and now - _recent_calls[0] >= RATE_LIMIT_WINDOW_SECONDS:
            _recent_calls.popleft()
        if len(_recent_calls) >= RATE_LIMIT_CALLS:
            raise SamToolkitError(
                f"Local web-search limit reached ({RATE_LIMIT_CALLS} per minute); {_NO_REQUEST}"
            )
        _recent_calls.append(now)


def _build_request(query: str, max_results: int, api_key: str) -> urllib.request.Request:
    body = json.dumps({"query": query, "max_results": max_results}).encode("utf-8")
    request = urllib.request.Request(
        OLLAMA_WEB_SEARCH_URL,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "sam-toolkit/0.1"},
    )
    # "Unredirected" headers are never copied onto a redirected request.
    request.add_unredirected_header("Authorization", f"Bearer {api_key}")
    return request


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    """Refuse every redirect; urllib then raises HTTPError with the 3xx status."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_url(request: urllib.request.Request):
    """The only place in SamToolkit that opens a network connection (replaced in tests)."""
    opener = urllib.request.build_opener(_RejectRedirects)
    return opener.open(request, timeout=TIMEOUT_SECONDS)


def _fetch_json(request: urllib.request.Request) -> object:
    """Send one request (no retries) and decode a size-limited JSON body."""
    try:
        with _open_url(request) as response:
            if response.status != 200:
                raise SamToolkitError(f"Web search provider returned unexpected HTTP status {response.status}")
            body = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise SamToolkitError(_http_error_message(exc.code)) from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise SamToolkitError("Web search request timed out; no retry was attempted") from None
        raise SamToolkitError("Web search provider is unreachable (offline, DNS or TLS failure); no retry was attempted") from None
    except TimeoutError:
        raise SamToolkitError("Web search request timed out; no retry was attempted") from None
    except (OSError, http.client.HTTPException):
        raise SamToolkitError("Web search connection failed while reading the response; no retry was attempted") from None
    if len(body) > MAX_RESPONSE_BYTES:
        raise SamToolkitError("Web search response exceeded the 1 MB size limit")
    try:
        return json.loads(body)
    except ValueError:
        raise SamToolkitError("Web search provider returned malformed JSON") from None


def _http_error_message(code: int) -> str:
    if 300 <= code < 400:
        return f"Web search provider attempted a redirect (HTTP {code}); redirects are refused"
    if code in (401, 403):
        return f"Web search authentication failed (HTTP {code}); check {API_KEY_ENV}"
    if code == 402:
        return "Web search provider reported a payment or billing requirement (HTTP 402); stopped without retrying"
    if code == 429:
        return "Web search provider rate limit or quota reached (HTTP 429); stopped without retrying"
    if 500 <= code < 600:
        return f"Web search provider is unavailable (HTTP {code}); no retry was attempted"
    return f"Web search provider returned HTTP {code}"


def _parse_results(payload: object, max_results: int) -> list[WebSearchHit]:
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise SamToolkitError("Web search provider returned an unexpected response shape")
    hits: list[WebSearchHit] = []
    for item in payload["results"]:
        if len(hits) == max_results:
            break
        if not isinstance(item, dict) or not _is_safe_url(item.get("url")):
            continue  # skip malformed entries and non-http(s) links
        hits.append({
            "title": _clean_text(item.get("title"), MAX_TITLE_CHARS),
            "url": item["url"],
            "snippet": _clean_text(item.get("content"), MAX_SNIPPET_CHARS),
        })
    return hits


def _is_safe_url(url: object) -> bool:
    if not isinstance(url, str) or len(url) > MAX_URL_CHARS or not url.isprintable() or " " in url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme.lower() in ("http", "https") and bool(parts.netloc)


def _clean_text(value: object, limit: int) -> str:
    """Replace control/invisible formatting characters, collapse whitespace, truncate."""
    if not isinstance(value, str):
        return ""
    printable = "".join(ch if ch.isprintable() else " " for ch in value)
    return " ".join(printable.split())[:limit]
