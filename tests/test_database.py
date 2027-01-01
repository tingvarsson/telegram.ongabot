import os
import unittest
from unittest.mock import patch

from ongabot import healthcheck
from ongabot.utils.database import database_path


class DatabasePathTest(unittest.TestCase):
    def test_db_path_is_used_when_set(self):
        with patch.dict(os.environ, {"DB_PATH": "/data/bot.db"}):
            self.assertEqual(database_path(), "/data/bot.db")

    def test_default_when_db_path_is_unset(self):
        with patch.dict(os.environ):
            os.environ.pop("DB_PATH", None)
            self.assertEqual(database_path(), "ongabot.db")
            # The healthcheck imports nothing from the bot, so it has its own copy of the default.
            self.assertEqual(str(healthcheck.heartbeat_path()), f"{database_path()}.heartbeat")


if __name__ == "__main__":
    unittest.main()
