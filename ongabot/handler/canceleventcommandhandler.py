"""This module contains the CancelEventCommandHandler class."""

import logging

from telegram import Update
from telegram.ext import CallbackContext, CommandHandler

from chat import Chat
from eventclose import close_event
from utils import helper
from utils.commands import CANCELEVENT
from utils.log import log

_logger = logging.getLogger(__name__)

_ALLOWED_ARGS = {"target_date"}


class CancelEventCommandHandler(CommandHandler):
    """Handler for /cancelevent command"""

    def __init__(self) -> None:
        super().__init__(CANCELEVENT.command, callback)


@log
async def callback(update: Update, context: CallbackContext) -> None:
    """Cancel active event as result of command /cancelevent [<date>|target_date=<date>]"""
    if update.effective_chat is None or update.message is None:
        _logger.warning("Received /cancelevent command with no effective chat or message.")
        return

    chat: Chat = context.bot_data.get_chat(update.effective_chat.id)
    active_events = chat.active_events

    if not active_events:
        await context.bot.send_message(
            update.effective_chat.id,
            "No known event to cancel! Create a new event with /newevent.",
        )
        _logger.debug("Tried to cancel without existing event.")
        return

    target_date = None

    args = context.args or []
    if args:
        try:
            named = helper.parse_named_args(args, _ALLOWED_ARGS)
        except ValueError as e:
            await update.message.reply_text(f"{e}\n\n{CANCELEVENT.usage}")
            return
        if "target_date" in named:
            try:
                target_date = helper.parse_date(named["target_date"], chat.today())
            except ValueError as e:
                await update.message.reply_text(f"{e}\n\n{CANCELEVENT.usage}")
                return

    candidates = None
    if target_date:
        # If target date provided, narrow down candidates to events matching the date
        candidates = [e for e in active_events if e.event_date == target_date]
    else:
        # If no target date provided, consider all active events as candidates for cancellation
        candidates = active_events

    if not candidates:
        spec = f" for {target_date}" if target_date else ""
        await update.message.reply_text(f"No active event found{spec}.")
        return

    if len(candidates) > 1:
        lines = ["Multiple active events match. Be more specific: /cancelevent <date> (or target_date=<date>):"]
        for candidate in sorted(candidates, key=lambda c: (c.event_date, c.start_time)):
            lines.append(f"  • {candidate.event_date} {candidate.start_time.strftime('%H:%M')}")
        lines.append(f"\n{CANCELEVENT.usage}")
        await context.bot.send_message(update.effective_chat.id, "\n".join(lines))
        return

    # At this point we have identified a single target event to cancel
    target_event = candidates[0]

    closed = await close_event(context.bot, chat, target_event, target_event.mark_cancelled)
    outcome = (
        "cancelled and its poll closed."
        if closed
        else "cancelled. Its poll could not be closed, but votes on it no longer count."
    )

    await context.bot.send_message(
        update.effective_chat.id,
        f"Event for {target_event.event_date} {outcome}"
        f"\nChanged your mind? Send /newevent day={target_event.event_date} for a new poll.",
    )
    _logger.debug("Cancelled event with poll_id %s", target_event.poll_id)
