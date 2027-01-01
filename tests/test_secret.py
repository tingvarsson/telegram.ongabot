import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from utils.secret import read_secret

LOGGER = "utils.secret"


class ReadSecretTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def _file(self, content: bytes) -> str:
        path = self.dir / "secret"
        path.write_bytes(content)
        os.environ["X_FILE"] = str(path)
        return str(path)

    def _assert_unreadable(self, path: str, level: str = "ERROR") -> str:
        with self.assertLogs(LOGGER, level=level) as logs:
            self.assertIsNone(read_secret("X"))
        self.assertIn("X_FILE", logs.output[0])
        self.assertIn(path, logs.output[0])
        return "\n".join(logs.output)

    def test_nothing_set(self):
        with self.assertNoLogs(LOGGER):
            self.assertIsNone(read_secret("X"))

    def test_empty_variables_count_as_unset(self):
        os.environ.update({"X": "", "X_FILE": ""})
        with self.assertNoLogs(LOGGER):
            self.assertIsNone(read_secret("X"))

    def test_plain_variable(self):
        os.environ["X"] = "made-up-value"
        with self.assertNoLogs(LOGGER):
            self.assertEqual(read_secret("X"), "made-up-value")

    def test_file_content_is_stripped_and_not_logged(self):
        os.environ["X"] = ""
        self._file(b"\xef\xbb\xbf  made-up-value\r\n")
        with self.assertLogs(LOGGER, level="DEBUG") as logs:
            self.assertEqual(read_secret("X"), "made-up-value")
        self.assertNotIn("made-up-value", "\n".join(logs.output))

    def test_plain_variable_wins_over_file_with_a_warning(self):
        os.environ["X"] = "from-variable"
        self._file(b"from-file")
        with self.assertLogs(LOGGER, level="WARNING") as logs:
            self.assertEqual(read_secret("X"), "from-variable")
        output = "\n".join(logs.output)
        self.assertIn("X_FILE", output)
        self.assertNotIn("from-variable", output)
        self.assertNotIn("from-file", output)

    def test_missing_file(self):
        path = str(self.dir / "missing")
        os.environ["X_FILE"] = path
        self._assert_unreadable(path)

    def test_directory(self):
        os.environ["X_FILE"] = str(self.dir)
        self._assert_unreadable(str(self.dir))

    def test_permission_denied(self):
        # Patched rather than chmod'ed: root, as in the container, can read any file.
        path = self._file(b"made-up-value")
        with patch.object(Path, "read_text", side_effect=PermissionError(13, "Permission denied")):
            self.assertIn("Permission denied", self._assert_unreadable(path))

    def test_content_that_is_not_utf8_is_not_logged(self):
        path = self._file(b"made-up-\xff-value")
        output = self._assert_unreadable(path)
        self.assertNotIn("made-up", output)
        self.assertNotIn("0xff", output)

    def test_content_with_inner_whitespace_or_control_characters_is_rejected(self):
        for separator in (b"\n", b"\r\n", b" ", b"\t", b"\x00", b"\x1b"):
            with self.subTest(separator=separator):
                output = self._assert_unreadable(self._file(b"made-up" + separator + b"value\n"))
                self.assertNotIn("made-up", output)
                self.assertNotIn("value\n", output)

    def test_file_variable_that_is_not_an_absolute_path_is_not_logged(self):
        os.environ["X_FILE"] = "made-up-key-123"
        with self.assertLogs(LOGGER, level="ERROR") as logs:
            self.assertIsNone(read_secret("X"))
        self.assertIn("X_FILE (not an absolute path", logs.output[0])
        self.assertNotIn("made-up-key-123", "\n".join(logs.output))

    def test_relative_path_is_read_but_not_logged(self):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.dir)
        for content, expected in ((b"made-up-value", "made-up-value"), (b"", None), (b"a b", None), (b"\xff", None)):
            with self.subTest(content=content):
                self._file(content)
                os.environ["X_FILE"] = "secret"
                with self.assertLogs(LOGGER, level="INFO") as logs:
                    self.assertEqual(read_secret("X"), expected)
                self.assertIn("X_FILE (not an absolute path", logs.output[0])
                self.assertNotIn("secret", logs.output[0].replace(LOGGER, ""))

    def test_empty_file(self):
        for content in (b"", b" \n"):
            with self.subTest(content=content):
                self._assert_unreadable(self._file(content))


if __name__ == "__main__":
    unittest.main()
