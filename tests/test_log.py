import inspect
import io
import logging
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ongabot.utils import log


class LogSyncTest(unittest.TestCase):
    def test_sync_function_returns_result(self):
        @log.log
        def add(a, b):
            return a + b

        self.assertEqual(add(1, 2), 3)

    def test_sync_function_preserves_name(self):
        @log.log
        def my_func():
            pass

        self.assertEqual(my_func.__name__, "my_func")

    def test_sync_decorated_is_not_coroutine_function(self):
        @log.log
        def my_func():
            return 1

        self.assertFalse(inspect.iscoroutinefunction(my_func))


class LogMethodSyncTest(unittest.TestCase):
    def test_sync_method_returns_result(self):
        class MyClass:
            @log.method
            def add(self, a, b):
                return a + b

        self.assertEqual(MyClass().add(1, 2), 3)

    def test_sync_method_preserves_name(self):
        class MyClass:
            @log.method
            def my_method(self):
                pass

        self.assertEqual(MyClass.my_method.__name__, "my_method")

    def test_sync_method_decorated_is_not_coroutine_function(self):
        class MyClass:
            @log.method
            def my_method(self):
                return 1

        self.assertFalse(inspect.iscoroutinefunction(MyClass.my_method))


class LogAsyncTest(unittest.TestCase):
    def test_async_decorated_is_coroutine_function(self):
        @log.log
        async def my_func():
            return 42

        self.assertTrue(inspect.iscoroutinefunction(my_func))

    def test_async_function_preserves_name(self):
        @log.log
        async def my_func():
            pass

        self.assertEqual(my_func.__name__, "my_func")


class LogAsyncExecutionTest(unittest.IsolatedAsyncioTestCase):
    async def test_async_function_executes_body(self):
        side_effects = []

        @log.log
        async def my_func():
            side_effects.append("ran")
            return 99

        result = await my_func()
        self.assertEqual(result, 99)
        self.assertEqual(side_effects, ["ran"])


class LogMethodAsyncTest(unittest.TestCase):
    def test_async_method_decorated_is_coroutine_function(self):
        class MyClass:
            @log.method
            async def my_method(self):
                return 42

        self.assertTrue(inspect.iscoroutinefunction(MyClass.my_method))

    def test_async_method_preserves_name(self):
        class MyClass:
            @log.method
            async def my_method(self):
                pass

        self.assertEqual(MyClass.my_method.__name__, "my_method")


class LogMethodAsyncExecutionTest(unittest.IsolatedAsyncioTestCase):
    async def test_async_method_executes_body(self):
        side_effects = []

        class MyClass:
            @log.method
            async def my_method(self):
                side_effects.append("ran")
                return 99

        result = await MyClass().my_method()
        self.assertEqual(result, 99)
        self.assertEqual(side_effects, ["ran"])


FAKE_TOKEN = "123456789:" + "A" * 35


class TokenRedactionTest(unittest.TestCase):
    def setUp(self):
        # A private logger tree: the handler sits on the parent, records come from a child,
        # the same shape as python-telegram-bot's loggers propagating to the root handler.
        self.stream = io.StringIO()
        self.handler = logging.StreamHandler(self.stream)
        self.handler.setFormatter(logging.Formatter("%(name)s %(message)s"))
        self.handler.addFilter(log.TokenRedactingFilter())
        self.parent = logging.getLogger("redaction-test")
        self.parent.addHandler(self.handler)
        self.parent.setLevel(logging.DEBUG)
        self.parent.propagate = False
        self.child = logging.getLogger("redaction-test.telegram.ext.ExtBot")

    def tearDown(self):
        self.parent.removeHandler(self.handler)

    def test_token_in_a_formatted_argument_is_masked(self):
        self.child.debug("Set Bot API URL: %s", f"https://api.telegram.org/bot{FAKE_TOKEN}")
        output = self.stream.getvalue()
        self.assertNotIn(FAKE_TOKEN, output)
        self.assertIn(f"https://api.telegram.org/bot{log.TOKEN_PLACEHOLDER}", output)

    def test_token_in_a_traceback_is_masked(self):
        try:
            raise RuntimeError(f"404 for url 'https://api.telegram.org/bot{FAKE_TOKEN}/getMe'")
        except RuntimeError:
            self.child.exception("request failed")
        output = self.stream.getvalue()
        self.assertNotIn(FAKE_TOKEN, output)
        self.assertIn("RuntimeError", output)

    def test_api_key_query_parameter_is_masked(self):
        # httpx's request log line for a YouTube search, key in the middle of the query string.
        self.child.info(
            'HTTP Request: %s %s "%s"',
            "GET",
            "https://www.googleapis.com/youtube/v3/search?part=snippet&key=AIzaSyFAKEfake-KEY_123&q=cs2",
            "HTTP/1.1 200 OK",
        )
        output = self.stream.getvalue()
        self.assertNotIn("AIzaSyFAKEfake-KEY_123", output)
        self.assertIn(f"&key={log.API_KEY_PLACEHOLDER}&q=cs2", output)

    def test_api_key_as_the_first_query_parameter_is_masked(self):
        self.child.info("GET https://www.googleapis.com/youtube/v3/videos?key=AIzaSyFAKE")
        self.assertIn(f"?key={log.API_KEY_PLACEHOLDER}", self.stream.getvalue())
        self.assertNotIn("AIzaSyFAKE", self.stream.getvalue())

    def test_giphy_api_key_parameter_is_masked(self):
        # httpx's request log line for a Giphy search, which names its key api_key.
        self.child.info(
            'HTTP Request: %s %s "%s"',
            "GET",
            "https://api.giphy.com/v1/gifs/search?api_key=GiPhYfAkE123abc&q=rage+quit&rating=pg-13",
            "HTTP/1.1 200 OK",
        )
        output = self.stream.getvalue()
        self.assertNotIn("GiPhYfAkE123abc", output)
        self.assertIn(f"?api_key={log.API_KEY_PLACEHOLDER}&q=rage+quit", output)

    def test_other_parameters_ending_in_key_are_left_alone(self):
        self.child.info("GET https://example.com/?apikey=visible&monkey=business")
        self.assertIn("apikey=visible&monkey=business", self.stream.getvalue())

    def test_messages_without_a_token_are_left_alone(self):
        self.child.info("chat_id=%s joined at %s", -1001345767319, "18:30:00")
        self.assertEqual(
            self.stream.getvalue(), "redaction-test.telegram.ext.ExtBot chat_id=-1001345767319 joined at 18:30:00\n"
        )

    def test_install_adds_the_filter_to_every_root_handler(self):
        root = logging.getLogger()
        handler = logging.NullHandler()
        root.addHandler(handler)
        try:
            log.redact_tokens_in_logs()
            self.assertTrue(any(isinstance(f, log.TokenRedactingFilter) for f in handler.filters))
        finally:
            root.removeHandler(handler)


class UncaughtExceptionTest(unittest.TestCase):
    def test_a_rejected_token_is_not_shown_and_still_fails_the_process(self):
        # The bot's own startup in a process of its own, since what counts is what Python does with
        # the crash. Only the call that would reach Telegram is replaced.
        script = """
import os
from unittest.mock import patch
import ongabot

def reject():
    try:
        raise ValueError("Unauthorized")
    except ValueError as e:
        raise RuntimeError(f"The token `{os.environ['API_TOKEN']}` was rejected by the server.") from e

with patch.object(ongabot.Application, "builder", side_effect=reject):
    ongabot.main()
"""
        source = Path(__file__).parent.parent / "ongabot"
        for token in (FAKE_TOKEN, "123456789:cut-short", "another-secret-by-mistake"):
            with self.subTest(token=token), tempfile.TemporaryDirectory() as directory:
                result = subprocess.run(
                    [sys.executable, "-c", script],
                    cwd=source,
                    env={**os.environ, "API_TOKEN": token, "DB_PATH": f"{directory}/test.db"},
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=30,
                )

                self.assertEqual(result.returncode, 1)
                self.assertNotIn(token, result.stdout + result.stderr)
                self.assertIn(f"RuntimeError: The token `{log.TOKEN_PLACEHOLDER}` was rejected", result.stderr)
                self.assertIn("ValueError: Unauthorized", result.stderr)

    def test_a_short_value_is_not_masked(self):
        with patch.object(log, "_known_tokens", set()) as known:
            log.mask_token("poll")
            self.assertEqual(known, set())

    def test_errors_go_to_the_log_and_a_keyboard_interrupt_to_python(self):
        with patch.object(sys, "excepthook"), patch.object(sys, "__excepthook__") as python_hook:
            log.log_uncaught_exceptions()
            error = RuntimeError("boom")
            with self.assertLogs(log.__name__, "CRITICAL") as logs:
                sys.excepthook(RuntimeError, error, None)
            python_hook.assert_not_called()

            interrupt = KeyboardInterrupt()
            with self.assertNoLogs(log.__name__):
                sys.excepthook(KeyboardInterrupt, interrupt, None)
            python_hook.assert_called_once_with(KeyboardInterrupt, interrupt, None)

        self.assertIn("RuntimeError: boom", logs.output[0])


class QuietNoisyLibraryLogsTest(unittest.TestCase):
    # The loggers that actually emit: httpx itself, and the executor apscheduler's job queue runs on.
    NAMES = ("httpx", "apscheduler.executors.default")

    def setUp(self):
        self.root = logging.getLogger()
        quieted = ("httpx", "apscheduler.executors")
        self.saved = [(self.root, self.root.level)] + [
            (logging.getLogger(n), logging.getLogger(n).level) for n in quieted
        ]
        for name in quieted:
            logging.getLogger(name).setLevel(logging.NOTSET)

    def tearDown(self):
        for logger, level in self.saved:
            logger.setLevel(level)

    def test_routine_lines_are_hidden_at_info_but_warnings_kept(self):
        self.root.setLevel(logging.INFO)
        log.quiet_noisy_library_logs()
        for name in self.NAMES:
            with self.subTest(logger=name):
                self.assertFalse(logging.getLogger(name).isEnabledFor(logging.INFO))
                self.assertTrue(logging.getLogger(name).isEnabledFor(logging.WARNING))

    def test_routine_lines_are_kept_at_debug(self):
        self.root.setLevel(logging.DEBUG)
        log.quiet_noisy_library_logs()
        for name in self.NAMES:
            with self.subTest(logger=name):
                self.assertTrue(logging.getLogger(name).isEnabledFor(logging.INFO))


if __name__ == "__main__":
    unittest.main()
