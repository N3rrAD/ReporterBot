import asyncio
import os

from fastapi import FastAPI, Request

import bot
from api._telegram import send_report
from api.webhook import process_update


app = FastAPI()


@app.get("/")
def read_root() -> dict[str, str]:
    return {"service": "ReporterDN", "status": "ok"}


@app.get("/api/webhook")
def webhook_health() -> dict[str, str]:
    return {"service": "ReporterDN webhook", "status": "ok"}


@app.post("/api/webhook")
async def telegram_webhook(request: Request) -> dict[str, bool]:
    update = await request.json()
    await process_update(update)
    return {"ok": True}


@app.get("/api/cron")
async def cron_report() -> dict[str, str | bool]:
    chat_id = bot.CHAT_ID or bot.STORE.get_state("chat_id")
    if not chat_id:
        return {"ok": False, "error": "TELEGRAM_CHAT_ID is not configured"}

    scope = os.getenv("SCHEDULED_REPORT_SCOPE", "overseas")
    await send_report(chat_id, scope)
    return {"ok": True, "scope": scope}
