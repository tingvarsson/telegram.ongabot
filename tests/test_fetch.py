"""The shared JSON fetcher: attempts, statuses, decoding and never raising."""

import asyncio
import logging
import unittest
from typing import Any, List
from unittest.mock import patch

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


def _fetcher(transport: httpx.AsyncBaseTransport, **overrides: Any) -> JsonFetcher:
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

    async def test_one_pool_is_created_on_first_use_and_then_reused(self) -> None:
        with patch.object(httpx, "AsyncClient", wraps=httpx.AsyncClient) as pool:
            fetcher = _fetcher(_Transport(_ok(), _ok()))
            pool.assert_not_called()

            await fetcher.fetch("/one")
            self.assertEqual(await fetcher.fetch("/two"), {"ok": True})

        pool.assert_called_once()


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

    async def test_a_header_the_http_stack_rejects_is_not_quoted(self) -> None:
        # The real transport, as the message to keep out of the log is written by the library
        # under it. The server is only there to be connected to: nothing is sent.
        async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await reader.read()
            writer.close()

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        transport = httpx.AsyncHTTPTransport()
        self.addAsyncCleanup(transport.aclose)
        port = server.sockets[0].getsockname()[1]
        fetcher = _fetcher(transport, base_url=f"http://127.0.0.1:{port}", attempts=1)

        with self.assertLogs(LOGGER, level="DEBUG") as logs:
            # A key read with a trailing space, which is not allowed in a header value.
            self.assertIsNone(await fetcher.fetch("/things", headers={"Authorization": "Bearer made-up-key "}))

        self.assertEqual(
            logs.output, [f"WARNING:{LOGGER}:Example request failed (attempt 1) for /things: LocalProtocolError"]
        )


if __name__ == "__main__":
    unittest.main()
