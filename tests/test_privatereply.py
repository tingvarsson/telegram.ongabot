import json
import unittest
from unittest.mock import MagicMock

from telegram import Bot, Message, Update
from telegram.constants import ParseMode
from telegram.ext import ApplicationHandlerStop
from telegram.request import BaseRequest

from ongabot.botdata import BotData
from ongabot.handler.authorizationhandler import NOT_ENABLED, callback
from ongabot.utils.privatereply import ephemeral_id, reply_privately

MODULE = reply_privately.__module__
GROUP_ID = -100123
USER_ID = 7


class _Telegram(BaseRequest):
    """Stands in for Telegram's servers: records each request as sent, and refuses those in refuse."""

    def __init__(self, refuse=()):
        self.requests = []
        self.refuse = refuse

    @property
    def read_timeout(self):
        return 1

    async def initialize(self):
        pass

    async def shutdown(self):
        pass

    async def do_request(self, url, method, request_data=None, **_):
        endpoint = url.rsplit("/", 1)[1]
        sent = request_data.parameters
        self.requests.append((endpoint, sent))
        if (endpoint, sent["chat_id"]) in self.refuse:
            return 400, json.dumps({"ok": False, "error_code": 400, "description": "Bad Request: refused"}).encode()
        result = True
        if endpoint == "sendMessage":
            result = {"message_id": 2, "date": 1, "chat": {"id": sent["chat_id"], "type": "private"}}
        return 200, json.dumps({"ok": True, "result": result}).encode()


def _command(telegram, *, chat_type="supergroup", ephemeral=None, sender=True):
    data = {
        "message_id": 0 if ephemeral else 1,
        "date": 1,
        "chat": {"id": USER_ID if chat_type == "private" else GROUP_ID, "type": chat_type},
        "text": "/debug",
    }
    if ephemeral:
        data["ephemeral_message_id"] = ephemeral
    if sender:
        data["from"] = {"id": USER_ID, "is_bot": False, "first_name": "Alice"}
    return Message.de_json(data, Bot("1:test", request=telegram))


class ReplyPrivatelyTest(unittest.IsolatedAsyncioTestCase):
    def test_ephemeral_id_tells_hidden_commands_from_open_ones(self):
        self.assertEqual(ephemeral_id(_command(_Telegram(), ephemeral=55)), 55)
        self.assertIsNone(ephemeral_id(_command(_Telegram())))

    async def test_a_hidden_command_gets_an_answer_only_its_sender_sees(self):
        telegram = _Telegram()

        await reply_privately(_command(telegram, ephemeral=55), "*hi*", parse_mode=ParseMode.MARKDOWN_V2)

        [(endpoint, sent)] = telegram.requests
        self.assertEqual(endpoint, "sendMessage")
        self.assertEqual(sent["chat_id"], GROUP_ID)
        self.assertEqual(sent["text"], "*hi*")
        self.assertEqual(sent["parse_mode"], "MarkdownV2")
        self.assertEqual(sent["ephemeral_message_parameters"], {"receiver_user_id": USER_ID})
        self.assertEqual(sent["reply_parameters"], {"ephemeral_message_id": 55})

    async def test_an_open_command_is_deleted_and_answered_in_the_private_chat(self):
        telegram = _Telegram()

        await reply_privately(_command(telegram), "hi")

        self.assertEqual(
            telegram.requests,
            [
                ("deleteMessage", {"chat_id": GROUP_ID, "message_id": 1}),
                ("sendMessage", {"chat_id": USER_ID, "text": "hi"}),
            ],
        )

    async def test_an_open_command_is_still_answered_when_it_cannot_be_deleted(self):
        telegram = _Telegram(refuse=[("deleteMessage", GROUP_ID)])

        with self.assertLogs(MODULE, "WARNING") as logs:
            await reply_privately(_command(telegram), "hi")

        self.assertIn("Could not delete", logs.output[0])
        self.assertEqual(telegram.requests[-1], ("sendMessage", {"chat_id": USER_ID, "text": "hi"}))

    async def test_a_refused_hidden_answer_goes_to_the_private_chat_and_never_to_the_group(self):
        telegram = _Telegram(refuse=[("sendMessage", GROUP_ID), ("sendMessage", USER_ID)])

        with self.assertLogs(MODULE, "WARNING") as logs:
            await reply_privately(_command(telegram, ephemeral=55), "hi")

        self.assertEqual(len(logs.output), 2)
        self.assertEqual([sent["chat_id"] for _, sent in telegram.requests], [GROUP_ID, USER_ID])
        self.assertIn("ephemeral_message_parameters", telegram.requests[0][1])

    async def test_a_private_chat_is_answered_as_usual(self):
        telegram = _Telegram()

        await reply_privately(_command(telegram, chat_type="private"), "hi")

        self.assertEqual(telegram.requests, [("sendMessage", {"chat_id": USER_ID, "text": "hi"})])

    async def test_a_message_without_a_sender_is_not_answered(self):
        telegram = _Telegram()

        with self.assertLogs(MODULE, "WARNING"):
            await reply_privately(_command(telegram, sender=False), "hi")

        self.assertEqual(telegram.requests, [])


class GateTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_hidden_command_in_an_unauthorized_group_is_refused_out_of_sight(self):
        telegram = _Telegram()
        context = MagicMock()
        context.bot_data = BotData()

        with self.assertRaises(ApplicationHandlerStop):
            await callback(Update(1, message=_command(telegram, ephemeral=55)), context)

        [(_, sent)] = telegram.requests
        self.assertEqual(sent["text"], NOT_ENABLED)
        self.assertEqual(sent["ephemeral_message_parameters"], {"receiver_user_id": USER_ID})

    async def test_a_hidden_command_is_blocked_even_when_the_refusal_cannot_be_sent(self):
        telegram = _Telegram(refuse=[("sendMessage", GROUP_ID), ("sendMessage", USER_ID)])
        context = MagicMock()
        context.bot_data = BotData()

        with self.assertRaises(ApplicationHandlerStop):
            await callback(Update(1, message=_command(telegram, ephemeral=55)), context)

        self.assertEqual(len(telegram.requests), 2)


if __name__ == "__main__":
    unittest.main()
