"""The shared JSON fetcher: attempts, statuses, decoding and never raising."""

import logging
import unittest
from typing import Any, List

import httpx

from ongabot.utils.fetch import JsonFetcher

LOGGER = "tests.fetch.caller"


class _Transport(httpx.MockTransport):
    """Answer requests with the given responses in turn, raising any that are exceptions."""

    def __init__(self, *answers: Any) -> None:
        self.requests: List[httpx.Request] = []
        self._answers = list(answers)
        super().__init__(self._answer)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _fetcher(transport: httpx.MockTransport, **overrides: Any) -> JsonFetcher:
    config: Any = {
        "service": "Example",
        "logger": logging.getLogger(LOGGER),
        "base_url": "https://example.com/api/",
        "timeout": 3.0,
        "attempts": 2,
    }
    config.update(overrides)
    return JsonFetcher(transport=transport, **config)


def _ok() -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


class SuccessTest(unittest.IsolatedAsyncioTestCase):
    async def test_returns_the_decoded_json(self) -> None:
        transport = _Transport(_ok())

        self.assertEqual(await _fetcher(transport).fetch("/things"), {"ok": True})
        self.assertEqual(len(transport.requests), 1)

    async def test_sends_path_params_headers_and_timeout(self) -> None:
        transport = _Transport(_ok())

        await _fetcher(transport).fetch("/things", {"q": "x"}, headers={"X-Extra": "yes"})

        (request,) = transport.requests
        self.assertEqual(str(request.url), "https://example.com/api/things?q=x")
        self.assertEqual(request.headers["x-extra"], "yes")
        self.assertEqual(request.extensions["timeout"]["read"], 3.0)

    async def test_the_pool_serves_one_request_after_another(self) -> None:
        fetcher = _fetcher(_Transport(_ok(), _ok()))

        await fetcher.fetch("/one")
        self.assertEqual(await fetcher.fetch("/two"), {"ok": True})


class FailureTest(unittest.IsolatedAsyncioTestCase):
    async def test_retries_after_a_request_error(self) -> None:
        transport = _Transport(httpx.ConnectTimeout("timed out"), _ok())

        with self.assertLogs(LOGGER, level="WARNING") as logs:
            self.assertEqual(await _fetcher(transport).fetch("/things"), {"ok": True})

        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(logs.output, [f"WARNING:{LOGGER}:Example request failed (attempt 1) for /things: timed out"])

    async def test_retries_after_a_bad_status(self) -> None:
        transport = _Transport(httpx.Response(503), _ok())

        with self.assertLogs(LOGGER, level="WARNING") as logs:
            self.assertEqual(await _fetcher(transport).fetch("/things"), {"ok": True})

        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(logs.output, [f"WARNING:{LOGGER}:Example returned HTTP 503 (attempt 1) for /things"])

    async def test_gives_up_after_the_last_attempt(self) -> None:
        transport = _Transport(httpx.Response(400), httpx.ConnectError("unreachable"))

        with self.assertLogs(LOGGER, level="WARNING") as logs:
            self.assertIsNone(await _fetcher(transport).fetch("/things"))

        self.assertEqual(len(transport.requests), 2)
        self.assertEqual(len(logs.records), 2)

    async def test_one_attempt_means_no_retry(self) -> None:
        transport = _Transport(httpx.Response(500))

        with self.assertLogs(LOGGER, level="WARNING"):
            self.assertIsNone(await _fetcher(transport, attempts=1).fetch("/things"))

        self.assertEqual(len(transport.requests), 1)

    async def test_a_no_data_status_is_neither_warned_about_nor_retried(self) -> None:
        transport = _Transport(httpx.Response(404))

        with self.assertLogs(LOGGER, level="DEBUG") as logs:
            self.assertIsNone(await _fetcher(transport, no_data_statuses=(404,)).fetch("/things"))

        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(logs.output, [f"DEBUG:{LOGGER}:Example has no data for /things (404)"])

    async def test_malformed_json_is_not_retried(self) -> None:
        transport = _Transport(httpx.Response(200, text="not json{"))

        with self.assertLogs(LOGGER, level="WARNING") as logs:
            self.assertIsNone(await _fetcher(transport).fetch("/things"))

        self.assertEqual(len(transport.requests), 1)
        self.assertIn("Example returned malformed JSON for /things:", logs.output[0])


class LoggingTest(unittest.IsolatedAsyncioTestCase):
    async def test_the_subject_replaces_the_path_and_secrets_stay_out(self) -> None:
        transport = _Transport(httpx.Response(500))
        fetcher = _fetcher(transport, attempts=1)

        with self.assertLogs(LOGGER, level="DEBUG") as logs:
            await fetcher.fetch(
                "/things", {"key": "param-secret"}, headers={"Authorization": "header-secret"}, subject="query='cats'"
            )

        self.assertEqual(logs.output, [f"WARNING:{LOGGER}:Example returned HTTP 500 (attempt 1) for query='cats'"])


if __name__ == "__main__":
    unittest.main()
