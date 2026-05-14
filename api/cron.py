import asyncio
import os
from http.server import BaseHTTPRequestHandler

import bot
from api._telegram import response, send_report


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        chat_id = bot.CHAT_ID or bot.STORE.get_state("chat_id")
        if not chat_id:
            response(self, 400, {"ok": False, "error": "TELEGRAM_CHAT_ID is not configured"})
            return

        scope = os.getenv("SCHEDULED_REPORT_SCOPE", "overseas")
        asyncio.run(send_report(chat_id, scope))
        response(self, 200, {"ok": True, "scope": scope})
