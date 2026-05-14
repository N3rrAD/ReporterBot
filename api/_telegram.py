import asyncio
import json
import os
import urllib.error
import urllib.request
from types import SimpleNamespace
from typing import Any

import bot


TELEGRAM_API = f"https://api.telegram.org/bot{bot.BOT_TOKEN}"


def _telegram(method: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"{TELEGRAM_API}/{method}",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def markup(value: Any) -> dict[str, Any] | None:
    return value.to_dict() if value else None


class TelegramBotAdapter:
    async def send_message(self, **kwargs: Any) -> dict[str, Any]:
        payload = {
            "chat_id": kwargs["chat_id"],
            "text": kwargs["text"],
        }
        if kwargs.get("parse_mode"):
            payload["parse_mode"] = kwargs["parse_mode"]
        if kwargs.get("reply_markup"):
            payload["reply_markup"] = markup(kwargs["reply_markup"])
        return await asyncio.to_thread(_telegram, "sendMessage", payload)


def send_message(chat_id: int | str, text: str, reply_markup: Any = None) -> None:
    payload = {"chat_id": chat_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = markup(reply_markup)
    _telegram("sendMessage", payload)


def edit_message(chat_id: int | str, message_id: int, text: str, reply_markup: Any = None) -> None:
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text}
    if reply_markup:
        payload["reply_markup"] = markup(reply_markup)
    _telegram("editMessageText", payload)


def answer_callback(callback_query_id: str) -> None:
    _telegram("answerCallbackQuery", {"callback_query_id": callback_query_id})


def context() -> SimpleNamespace:
    return SimpleNamespace(bot=TelegramBotAdapter())


async def send_report(chat_id: int | str, scope: str) -> None:
    await bot.create_and_send_report(context(), chat_id, scope=scope)


def response(handler: Any, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)
