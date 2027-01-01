"""This module contains log decorator and the bot-token and API-key log redaction."""

import functools
import inspect
import logging
import re
import sys
import traceback
from types import TracebackType
from typing import Any, Callable, TypeVar, cast

F = TypeVar("F", bound=Callable[..., Any])  # pylint: disable=invalid-name

# A Bot API token is "<bot id>:<secret>". It ends up in logs inside API URLs
# ("https://api.telegram.org/bot<token>/getMe"): python-telegram-bot logs them at DEBUG,
# httpx at INFO, and HTTP errors carry them in exception messages.
_BOT_TOKEN = re.compile(r"\d{5,}:[A-Za-z0-9_-]{30,}")
TOKEN_PLACEHOLDER = "<bot-token>"
# Google APIs (YouTube Data API) take their key as a "key=" query parameter and Giphy as
# "api_key=", so httpx's INFO request log would otherwise print it with every search.
_API_KEY_PARAM = re.compile(r"([?&](?:api_)?key=)[^&\s'\"]+")
API_KEY_PLACEHOLDER = "<api-key>"
# The configured token, masked whatever it looks like: a mistyped one, or another secret put in its
# place, doesn't match _BOT_TOKEN, and Telegram's refusal of it quotes it.
_known_tokens: set[str] = set()
# Anything shorter is no secret, and masking it would garble ordinary words in the log.
_MIN_TOKEN_LENGTH = 8


def mask_token(token: str) -> None:
    """Mask this exact token in the log from now on."""
    if len(token) >= _MIN_TOKEN_LENGTH:
        _known_tokens.add(token)


def _redact(text: str) -> str:
    """Mask bot tokens and key= and api_key= query parameters in text."""
    for token in _known_tokens:
        text = text.replace(token, TOKEN_PLACEHOLDER)
    return _API_KEY_PARAM.sub(r"\g<1>" + API_KEY_PLACEHOLDER, _BOT_TOKEN.sub(TOKEN_PLACEHOLDER, text))


class TokenRedactingFilter(logging.Filter):  # pylint: disable=too-few-public-methods  # filter() is the API
    """Mask Telegram bot tokens and API keys in a record's message and traceback before it is written."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = None
        if record.exc_info and not record.exc_text:
            # Formatter reuses exc_text when set, so the traceback is only rendered (redacted) once.
            text = "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
            record.exc_text = _redact(text)
        return True


def redact_tokens_in_logs() -> None:
    """Install the token filter on the root handlers.

    Handler filters see every record that reaches them, including those propagated from
    library loggers; a filter on a logger would only cover records logged on that logger.
    """
    for handler in logging.getLogger().handlers:
        handler.addFilter(TokenRedactingFilter())


def _log_uncaught(exc_type: type[BaseException], exception: BaseException, exc_traceback: TracebackType | None) -> None:
    """sys.excepthook that logs what is about to end the process, instead of printing it."""
    if not issubclass(exc_type, Exception):
        sys.__excepthook__(exc_type, exception, exc_traceback)  # Ctrl-C and the like
        return
    logging.getLogger(__name__).critical(
        "Stopped by an unexpected error", exc_info=(exc_type, exception, exc_traceback)
    )


def log_uncaught_exceptions() -> None:
    """Send a crash's traceback through the log, where redact_tokens_in_logs() masks it.

    Python prints it straight to stderr otherwise, past every log filter, and the error for a bot
    token that Telegram rejects quotes the token. The exit code stays 1.
    """
    sys.excepthook = _log_uncaught


# Libraries that log routine activity at INFO, which would bury the bot's own lines.
_NOISY_LOGGERS = (
    # Every request, and the bot long-polls getUpdates around the clock. Failed requests still
    # surface through the bot's own warnings and the error handler.
    "httpx",
    # "Running job" and "executed successfully" on every run of every repeating job. Missed runs
    # (WARNING) and jobs that raise (ERROR) still get through.
    "apscheduler.executors",
)


def quiet_noisy_library_logs() -> None:
    """Keep libraries' routine INFO lines out of the log unless the root level is DEBUG.

    Call after logging.basicConfig().
    """
    if logging.getLogger().getEffectiveLevel() > logging.DEBUG:
        for name in _NOISY_LOGGERS:
            logging.getLogger(name).setLevel(logging.WARNING)


def log(func: F) -> F:
    """Log decorator to give ENTER/EXIT logs of a function"""
    if inspect.iscoroutinefunction(func):

        @functools.wraps(func)
        async def async_decorator(*args: object, **kwargs: object) -> Any:
            logger = logging.getLogger(func.__module__)
            logger.debug("ENTER: %s", func.__name__)
            result = await func(*args, **kwargs)
            logger.debug("RESULT: %s", result)
            logger.debug("EXIT: %s", func.__name__)
            return result

        return cast(F, async_decorator)

    @functools.wraps(func)
    def sync_decorator(*args: object, **kwargs: object) -> Any:
        logger = logging.getLogger(func.__module__)
        logger.debug("ENTER: %s", func.__name__)
        result = func(*args, **kwargs)
        logger.debug("RESULT: %s", result)
        logger.debug("EXIT: %s", func.__name__)
        return result

    return cast(F, sync_decorator)


def method(func: F) -> F:
    """Log decorator to give ENTER/EXIT logs of a class method"""
    if inspect.iscoroutinefunction(func):

        @functools.wraps(func)
        async def async_decorator(self: object, *args: object, **kwargs: object) -> Any:
            logger = logging.getLogger(func.__module__)
            logger.debug("ENTER: %s", func.__name__)
            result = await func(self, *args, **kwargs)
            logger.debug("RESULT: %s", result)
            logger.debug("EXIT: %s", func.__name__)
            return result

        return cast(F, async_decorator)

    @functools.wraps(func)
    def sync_decorator(self: object, *args: object, **kwargs: object) -> Any:
        logger = logging.getLogger(func.__module__)
        logger.debug("ENTER: %s", func.__name__)
        result = func(self, *args, **kwargs)
        logger.debug("RESULT: %s", result)
        logger.debug("EXIT: %s", func.__name__)
        return result

    return cast(F, sync_decorator)
