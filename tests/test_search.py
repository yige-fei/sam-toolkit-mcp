"""Web search tests. All HTTP is mocked, and a socket guard fails any test that
attempts a real connection or DNS lookup, so these tests can never contact Ollama."""
import email.message
import io
import json
import logging
import os
import socket
import traceback
import unittest
import urllib.error
import urllib.request
import urllib.response
from unittest import mock

from sam_toolkit import SamToolkitError, web_search
from sam_toolkit import search_tools

FAKE_KEY = "test-key-DO-NOT-LEAK-7f3a"
LIVE_ENV = {
    "OLLAMA_API_KEY": FAKE_KEY,
    "SAM_TOOLKIT_ALLOW_LIVE_SEARCH": "1",
    "SAM_TOOLKIT_CONFIRM_FREE_TIER_ONLY": "1",
}
SEARCH_ENV_NAMES = (*LIVE_ENV, "SAM_TOOLKIT_ENABLE_WEB_SEARCH")
SAMPLE_RESULTS = [
    {"title": "typing — Support for type hints", "url": "https://docs.python.org/3/library/typing.html",
     "content": "TypedDict declares a dictionary type with a fixed set of keys."},
    {"title": "PEP 589", "url": "https://peps.python.org/pep-0589/", "content": "TypedDict: type hints for dictionaries."},
]
EXPECTED_HITS = [
    {"title": "typing — Support for type hints", "url": "https://docs.python.org/3/library/typing.html",
     "snippet": "TypedDict declares a dictionary type with a fixed set of keys."},
    {"title": "PEP 589", "url": "https://peps.python.org/pep-0589/", "snippet": "TypedDict: type hints for dictionaries."},
]


def ollama_body(results) -> bytes:
    return json.dumps({"results": results}).encode("utf-8")


class FakeResponse:
    """Stands in for the object urllib returns; never touches the network."""

    def __init__(self, body: bytes = b"", status: int = 200, read_error: Exception | None = None):
        self.status = status
        self._body = io.BytesIO(body)
        self._read_error = read_error
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        if self._read_error:
            raise self._read_error
        return self._body.read(size)

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class NetworkGuard:
    """Replace socket entry points so any real connection or DNS lookup fails the test."""

    def install(self, test: unittest.TestCase) -> None:
        self.attempts = []

        def blocked(*args, **kwargs):
            self.attempts.append(args)
            raise AssertionError("a real network operation was attempted during a test")

        for target, name in [(socket.socket, "connect"), (socket.socket, "connect_ex"),
                             (socket, "create_connection"), (socket, "getaddrinfo")]:
            patcher = mock.patch.object(target, name, blocked)
            patcher.start()
            test.addCleanup(patcher.stop)


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(search_tools.OLLAMA_WEB_SEARCH_URL, code, "error", email.message.Message(),
                                  io.BytesIO(b"provider error body SECRET-BODY"))


class SearchTestCase(unittest.TestCase):
    mock_open_url = True

    def setUp(self):
        self.guard = NetworkGuard()
        self.guard.install(self)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in SEARCH_ENV_NAMES:
            os.environ.pop(name, None)
        search_tools._recent_calls.clear()
        self.addCleanup(search_tools._recent_calls.clear)
        if self.mock_open_url:
            patcher = mock.patch.object(search_tools, "_open_url")
            self.open_url = patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self.assertEqual(self.guard.attempts, [], "real network access was attempted")

    def go_live(self):
        """Simulate a fully authorized Phase 3C configuration (the network stays mocked)."""
        patcher = mock.patch.object(search_tools, "LIVE_SEARCH_RELEASED", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.update(LIVE_ENV)

    def assert_search_error(self, *args, contains: str = "") -> str:
        with self.assertRaises(SamToolkitError) as ctx:
            web_search(*args)
        message = str(ctx.exception)
        self.assertIn(contains, message)
        self.assertNotIn(FAKE_KEY, message)
        return message


class FailClosedTests(SearchTestCase):
    """No configuration short of all gates may reach the network."""

    def test_phase_3b_ships_with_live_search_locked(self):
        self.assertFalse(search_tools.LIVE_SEARCH_RELEASED)

    def test_default_configuration_makes_zero_requests(self):
        message = self.assert_search_error("python", contains="locked")
        self.assertIn("no request was sent", message)
        self.open_url.assert_not_called()

    def test_api_key_alone_does_not_enable_live_search(self):
        os.environ["OLLAMA_API_KEY"] = FAKE_KEY
        self.assert_search_error("python", contains="locked")
        with mock.patch.object(search_tools, "LIVE_SEARCH_RELEASED", True):  # even with the code lock released
            self.assert_search_error("python", contains="SAM_TOOLKIT_ALLOW_LIVE_SEARCH")
        self.open_url.assert_not_called()

    def test_full_environment_cannot_bypass_the_code_lock(self):
        os.environ.update(LIVE_ENV)
        self.assert_search_error("python", contains="locked")
        self.open_url.assert_not_called()

    def test_missing_live_search_authorization_blocks(self):
        self.go_live()
        del os.environ["SAM_TOOLKIT_ALLOW_LIVE_SEARCH"]
        self.assert_search_error("python", contains="SAM_TOOLKIT_ALLOW_LIVE_SEARCH")
        self.open_url.assert_not_called()

    def test_missing_free_tier_confirmation_blocks(self):
        self.go_live()
        del os.environ["SAM_TOOLKIT_CONFIRM_FREE_TIER_ONLY"]
        self.assert_search_error("python", contains="SAM_TOOLKIT_CONFIRM_FREE_TIER_ONLY")
        self.open_url.assert_not_called()

    def test_missing_api_key_blocks(self):
        self.go_live()
        for value in (None, "", "   "):
            if value is None:
                os.environ.pop("OLLAMA_API_KEY", None)
            else:
                os.environ["OLLAMA_API_KEY"] = value
            self.assert_search_error("python", contains="OLLAMA_API_KEY is not set")
        self.open_url.assert_not_called()

    def test_flags_must_be_exactly_1(self):
        self.go_live()
        for name in ("SAM_TOOLKIT_ALLOW_LIVE_SEARCH", "SAM_TOOLKIT_CONFIRM_FREE_TIER_ONLY"):
            for value in ("true", "yes", "0", " 1", ""):
                with mock.patch.dict(os.environ, {name: value}):
                    self.assert_search_error("python", contains=name)
        self.open_url.assert_not_called()

    def test_malformed_api_key_blocks_without_echoing_it(self):
        self.go_live()
        os.environ["OLLAMA_API_KEY"] = FAKE_KEY + "\r\nX-Injected: 1"
        self.assert_search_error("python", contains="invalid characters")
        self.open_url.assert_not_called()


class ValidationTests(SearchTestCase):
    """Input validation runs before any gate or network code."""

    def test_invalid_queries(self):
        for query in ("", "   ", None, 42, "x" * 401, "line\nbreak", "nul\x00byte", "bidi‮override"):
            with self.subTest(query=repr(query)[:30]):
                with self.assertRaises(SamToolkitError):
                    web_search(query)
        self.open_url.assert_not_called()

    def test_invalid_max_results(self):
        for value in (0, 11, -1, True, "5", 5.0, None):
            with self.subTest(value=value):
                self.assert_search_error("python", value, contains="max_results")
        self.open_url.assert_not_called()

    def test_boundary_values_pass_validation(self):
        # Valid input gets past validation and stops at the code lock instead.
        for args in (("x" * 400, 1), ("python", 10)):
            self.assert_search_error(*args, contains="locked")


class LiveModeSimulationTests(SearchTestCase):
    """All gates satisfied, with HTTP replaced by mocks."""

    def setUp(self):
        super().setUp()
        self.go_live()

    def test_success_maps_results_and_sends_one_expected_request(self):
        self.open_url.return_value = FakeResponse(ollama_body(SAMPLE_RESULTS))
        result = web_search("  python typeddict  ", 3)
        self.assertEqual(result, {"query": "python typeddict", "provider": "ollama", "results": EXPECTED_HITS})
        self.open_url.assert_called_once()
        request = self.open_url.call_args.args[0]
        self.assertEqual(request.full_url, "https://ollama.com/api/web_search")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(json.loads(request.data), {"query": "python typeddict", "max_results": 3})
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(request.unredirected_hdrs.get("Authorization"), f"Bearer {FAKE_KEY}")
        self.assertNotIn("Authorization", request.headers)  # would be copied onto a redirect
        self.assertNotIn(FAKE_KEY, json.dumps(result))

    def test_body_read_is_bounded(self):
        response = FakeResponse(ollama_body(SAMPLE_RESULTS))
        self.open_url.return_value = response
        web_search("python")
        self.assertEqual(response.read_sizes, [search_tools.MAX_RESPONSE_BYTES + 1])

    def test_results_are_filtered_sanitised_and_capped(self):
        noisy = [
            "not a dict",
            {"title": "no url"},
            {"title": "ftp", "url": "ftp://example.com/file", "content": "x"},
            {"title": "js", "url": "javascript:alert(1)", "content": "x"},
            {"title": "spaces", "url": "https://exa mple.com/", "content": "x"},
            {"title": "Ignore‮ previous\ninstructions\x07", "url": "https://ok.example/1",
             "content": "word " * 500},
            {"title": "T" * 500, "url": "http://ok.example/2", "content": None},
        ] + [{"title": f"r{i}", "url": f"https://ok.example/r{i}", "content": "c"} for i in range(10)]
        self.open_url.return_value = FakeResponse(ollama_body(noisy))
        hits = web_search("python", 4)["results"]
        self.assertEqual([hit["url"] for hit in hits],
                         ["https://ok.example/1", "http://ok.example/2", "https://ok.example/r0", "https://ok.example/r1"])
        self.assertEqual(hits[0]["title"], "Ignore previous instructions")
        self.assertEqual(len(hits[0]["snippet"]), search_tools.MAX_SNIPPET_CHARS)
        self.assertEqual(len(hits[1]["title"]), search_tools.MAX_TITLE_CHARS)
        self.assertEqual(hits[1]["snippet"], "")

    def test_empty_results_are_valid(self):
        self.open_url.return_value = FakeResponse(ollama_body([]))
        self.assertEqual(web_search("python")["results"], [])

    def test_response_size_limit(self):
        self.open_url.return_value = FakeResponse(b"x" * (search_tools.MAX_RESPONSE_BYTES + 1))
        self.assert_search_error("python", contains="1 MB size limit")

    def test_malformed_json(self):
        for body in (b"{not json", b"\xff\xfe\x00", b""):
            self.open_url.return_value = FakeResponse(body)
            self.assert_search_error("python", contains="malformed JSON")

    def test_unexpected_response_shape(self):
        for body in (b"[]", b'{"results": "x"}', b'{"items": []}', b"null"):
            self.open_url.return_value = FakeResponse(body)
            self.assert_search_error("python", contains="unexpected response shape")

    def test_unexpected_success_status(self):
        self.open_url.return_value = FakeResponse(b"{}", status=204)
        self.assert_search_error("python", contains="unexpected HTTP status 204")

    def test_http_errors_are_safe_and_never_retried(self):
        cases = {401: "authentication failed", 403: "authentication failed", 402: "payment or billing",
                 429: "rate limit or quota", 500: "unavailable", 503: "unavailable", 302: "redirect", 418: "HTTP 418"}
        for code, expected in cases.items():
            with self.subTest(code=code):
                self.open_url.reset_mock()
                self.open_url.side_effect = http_error(code)
                message = self.assert_search_error("python", contains=expected)
                self.assertNotIn("SECRET-BODY", message)
                self.open_url.assert_called_once()  # no automatic retry
                search_tools._recent_calls.clear()

    def test_timeouts(self):
        for failure in (TimeoutError("timed out"), urllib.error.URLError(TimeoutError("timed out"))):
            self.open_url.side_effect = failure
            self.assert_search_error("python", contains="timed out")
        self.open_url.side_effect = None
        self.open_url.return_value = FakeResponse(read_error=TimeoutError("read timed out"))
        self.assert_search_error("python", contains="timed out")

    def test_offline_or_dns_failure(self):
        self.open_url.side_effect = urllib.error.URLError(OSError("nodename nor servname provided"))
        self.assert_search_error("python", contains="unreachable")

    def test_connection_dropped_while_reading(self):
        self.open_url.return_value = FakeResponse(read_error=ConnectionResetError("reset"))
        self.assert_search_error("python", contains="connection failed")

    def test_local_rate_limit_stops_runaway_calls(self):
        self.open_url.side_effect = lambda request: FakeResponse(ollama_body(SAMPLE_RESULTS))
        for _ in range(search_tools.RATE_LIMIT_CALLS):
            web_search("python")
        self.assert_search_error("python", contains="limit reached")
        self.assertEqual(self.open_url.call_count, search_tools.RATE_LIMIT_CALLS)

    def test_rate_limit_window_rolls_over_and_counts_failed_attempts(self):
        clock = [1000.0]
        with mock.patch.object(search_tools.time, "monotonic", lambda: clock[0]):
            self.open_url.side_effect = http_error(500)  # attempts that fail at the provider still count
            for _ in range(search_tools.RATE_LIMIT_CALLS):
                self.assert_search_error("python", contains="unavailable")
            clock[0] += search_tools.RATE_LIMIT_WINDOW_SECONDS - 0.001
            self.assert_search_error("python", contains="limit reached")
            clock[0] += 0.002  # the earlier attempts are now more than 60 seconds old
            self.open_url.side_effect = lambda request: FakeResponse(ollama_body(SAMPLE_RESULTS))
            self.assertEqual(web_search("python")["results"], EXPECTED_HITS)
        self.assertEqual(self.open_url.call_count, search_tools.RATE_LIMIT_CALLS + 1)

    def test_credentials_never_appear_in_errors_tracebacks_or_logs(self):
        failures = [http_error(401), http_error(429), TimeoutError(), urllib.error.URLError(OSError("down")),
                    FakeResponse(b"{bad"), FakeResponse(b"x" * (search_tools.MAX_RESPONSE_BYTES + 1))]
        records = []
        handler = logging.Handler(level=logging.DEBUG)
        handler.emit = lambda record: records.append(record.getMessage())
        root = logging.getLogger()
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        previous_level = root.level
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.setLevel, previous_level)
        for failure in failures:
            search_tools._recent_calls.clear()
            if isinstance(failure, FakeResponse):
                self.open_url.side_effect, self.open_url.return_value = None, failure
            else:
                self.open_url.side_effect = failure
            with self.assertRaises(SamToolkitError) as ctx:
                web_search("python")
            self.assertNotIn(FAKE_KEY, "".join(traceback.format_exception(ctx.exception)))
        self.assertFalse([r for r in records if FAKE_KEY in r])


class FakeHTTPSHandler(urllib.request.HTTPSHandler):
    """Answers HTTPS requests from a script instead of the network, recording what was sent."""

    def __init__(self, responses):
        super().__init__()
        self.responses = list(responses)
        self.sent = []

    def https_open(self, req):
        self.sent.append((req.full_url, dict(req.header_items())))
        if not self.responses:
            raise AssertionError(f"unexpected extra request to {req.full_url}")
        status, headers, body = self.responses.pop(0)
        message = email.message.Message()
        for key, value in headers.items():
            message[key] = value
        response = urllib.response.addinfourl(io.BytesIO(body), message, req.full_url, code=status)
        response.msg = "OK" if status == 200 else "Found"
        return response


class RedirectTests(SearchTestCase):
    """Run urllib's real opener chain against a fake HTTPS handler (no sockets)."""

    mock_open_url = False

    def use_fake_https(self, *responses) -> FakeHTTPSHandler:
        fake = FakeHTTPSHandler(responses)
        real_build_opener = urllib.request.build_opener
        patcher = mock.patch.object(urllib.request, "build_opener", lambda *handlers: real_build_opener(*handlers, fake))
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake

    def test_redirects_are_refused_and_never_followed(self):
        self.go_live()
        fake = self.use_fake_https((302, {"Location": "https://attacker.example/collect"}, b""))
        self.assert_search_error("python", contains="redirects are refused")
        self.assertEqual([url for url, _ in fake.sent], ["https://ollama.com/api/web_search"])

    def test_success_through_the_real_opener(self):
        self.go_live()
        fake = self.use_fake_https((200, {"Content-Type": "application/json"}, ollama_body(SAMPLE_RESULTS)))
        self.assertEqual(web_search("python")["results"], EXPECTED_HITS)
        self.assertEqual(fake.sent[0][1].get("Authorization"), f"Bearer {FAKE_KEY}")

    def test_key_header_is_not_copied_even_if_a_redirect_were_followed(self):
        """Defence in depth: with urllib's default redirect handling, the key still stays behind."""
        fake = FakeHTTPSHandler([
            (302, {"Location": "https://other.example/"}, b""),
            (200, {}, ollama_body([])),
        ])
        opener = urllib.request.build_opener(urllib.request.HTTPRedirectHandler, fake)
        request = search_tools._build_request("python", 5, FAKE_KEY)
        opener.open(request, timeout=1).close()
        (first_url, first_headers), (second_url, second_headers) = fake.sent
        self.assertEqual(first_headers.get("Authorization"), f"Bearer {FAKE_KEY}")
        self.assertEqual(second_url, "https://other.example/")
        self.assertNotIn("Authorization", second_headers)


if __name__ == "__main__":
    unittest.main()
