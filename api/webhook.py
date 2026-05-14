import asyncio
import json
from http.server import BaseHTTPRequestHandler

import bot
from api._telegram import answer_callback, context, edit_message, response, send_message, send_report


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        response(self, 200, {"ok": True, "service": "ReporterDN webhook"})

    def do_POST(self) -> None:
        length = int(self.headers.get("content-length", "0"))
        update = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        asyncio.run(process_update(update))
        response(self, 200, {"ok": True})


async def process_update(update: dict) -> None:
    if "message" in update:
        message = update["message"]
        chat_id = message["chat"]["id"]
        text = message.get("text", "")
        if text.startswith("/start"):
            bot.STORE.set_state("chat_id", str(chat_id))
            send_message(
                chat_id,
                "ReporterDN is ready. Choose what you want next.",
                reply_markup=bot.main_keyboard(),
            )
        elif text.startswith("/report"):
            send_message(chat_id, "Choose the kind of issue you want:", reply_markup=bot.scope_keyboard())
        elif text.startswith("/sources"):
            send_message(chat_id, bot.format_sources(), reply_markup=bot.main_keyboard())
        elif text.startswith("/stats"):
            send_message(
                chat_id,
                f"Reported issues remembered: {bot.STORE.count_reported()}",
                reply_markup=bot.main_keyboard(),
            )
        elif text.startswith("/next"):
            send_message(
                chat_id,
                "On Vercel, scheduled reports are controlled by Vercel Cron.",
                reply_markup=bot.main_keyboard(),
            )
        else:
            send_message(chat_id, "Use the buttons below.", reply_markup=bot.main_keyboard())
        return

    if "callback_query" not in update:
        return

    query = update["callback_query"]
    answer_callback(query["id"])
    data = query.get("data", "")
    message = query["message"]
    chat_id = message["chat"]["id"]
    message_id = message["message_id"]

    if data == "menu":
        edit_message(chat_id, message_id, "ReporterDN is ready. Choose what you want next.", bot.main_keyboard())
    elif data in {"choose_scope", "report_now"}:
        edit_message(chat_id, message_id, "Choose the kind of issue you want:", bot.scope_keyboard())
    elif data.startswith("report_scope:"):
        scope = data.split(":", maxsplit=1)[1]
        edit_message(chat_id, message_id, f"Finding a fresh {scope} issue now...")
        await send_report(chat_id, scope)
    elif data.startswith("angle:"):
        item_json = bot.STORE.get_state("last_report_item")
        if not item_json:
            edit_message(chat_id, message_id, "Generate a report first.", bot.main_keyboard())
            return
        angle = data.split(":", maxsplit=1)[1]
        edit_message(chat_id, message_id, "Writing that angle now...")
        report = await bot.generate_angle_report(bot.NewsItem.from_json(item_json), angle)
        await bot.send_long_message(context(), chat_id, report)
        send_message(chat_id, "Want another angle?", bot.followup_keyboard())
    elif data == "sources":
        edit_message(chat_id, message_id, bot.format_sources(), bot.main_keyboard())
    elif data == "stats":
        edit_message(chat_id, message_id, f"Reported issues remembered: {bot.STORE.count_reported()}", bot.main_keyboard())
    elif data == "next":
        edit_message(chat_id, message_id, "On Vercel, scheduled reports are controlled by Vercel Cron.", bot.main_keyboard())
