"""Guard for command callbacks: check that an update has what a command needs before it runs.

An edited command is delivered to the command handlers again, but with the message in
edited_message, so update.message is None. Edits are stopped here rather than filtered out at
registration, which would silence the log line and would not cover the job queue or user data.
"""

import functools
import logging
from enum import Enum
from typing import Any, Callable, Coroutine

from telegram import Update
from telegram.ext import CallbackContext

Callback = Callable[[Update, CallbackContext], Coroutine[Any, Any, None]]


class Need(Enum):
    """What a command can require beyond a message and a chat. The value is what the log calls it."""

    USER = "user"
    USER_DATA = "user data"
    JOB_QUEUE = "job queue"


# Looked up only for the commands that ask for them.
_LOOKUPS: "dict[Need, Callable[[Update, CallbackContext], object]]" = {
    Need.USER: lambda update, _: update.effective_user,
    Need.USER_DATA: lambda _, context: context.user_data,
    Need.JOB_QUEUE: lambda _, context: context.job_queue,
}


def requires(command: str, *needs: Need) -> Callable[[Callback], Callback]:
    """Run the decorated callback only when the update has a message, a chat and every one of needs.

    Otherwise one ERROR line naming everything missing is logged under the callback's own module,
    and nothing else happens. Put it inside @log, so ENTER/EXIT lines still appear.
    """

    def decorate(func: Callback) -> Callback:
        logger = logging.getLogger(func.__module__)

        @functools.wraps(func)
        async def guarded(update: Update, context: CallbackContext) -> None:
            checks: "list[tuple[str, object]]" = [("message", update.message), ("chat", update.effective_chat)]
            checks += [(need.value, _LOOKUPS[need](update, context)) for need in needs]
            missing = [name for name, value in checks if value is None]
            if missing:
                logger.error("Received /%s command without %s", command, ", ".join(missing))
                return
            await func(update, context)

        return guarded

    return decorate
