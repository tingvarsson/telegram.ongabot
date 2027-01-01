"""Where the bot keeps its persistence database."""

import os


def database_path() -> str:
    """The path in DB_PATH, or ongabot.db in the working directory when it is unset.

    healthcheck.heartbeat_path() repeats this default, since that module is kept free of bot
    imports. tests/test_database.py checks that the two agree.
    """
    return os.getenv("DB_PATH", "ongabot.db")
