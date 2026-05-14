# ReporterDN Geopolitical News Bot

Telegram bot that finds one fresh geopolitical issue from reputable news RSS feeds, explains the context, and focuses on how it could affect Singapore across defence, economy, diplomacy, society, energy, supply chains, and cyber/security.

It remembers reported issues in SQLite so it avoids sending the same issue again. You can request a report manually with inline buttons, and it also schedules one random daily report within your configured time window.

## Setup

1. Create a Telegram bot with BotFather and copy the token.
2. Copy `.env.example` to `.env`.
3. Fill in:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID` is optional; if omitted, send `/start` to the bot once and it will remember your chat ID.
4. Install dependencies:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

5. Run the bot:

```powershell
python bot.py
```

## Telegram Commands

- `/start` shows inline buttons.
- `/report` generates the next unreported issue immediately.
- `/sources` lists configured feeds.
- `/stats` shows how many issues have been reported.
- `/next` shows the next scheduled report time.

## Notes

- Default overseas feeds include CNA World/Asia, The Straits Times Asia/World/Business, BBC World/Business, Al Jazeera, DW, The Guardian, NPR, France 24, The Diplomat, and War on the Rocks.
- Default local feeds include CNA Singapore and The Straits Times Singapore.
- Edit `LOCAL_NEWS_FEEDS` or `OVERSEAS_NEWS_FEEDS` in `.env` to add or remove sources.
- The bot uses RSS excerpts plus article text extraction where available. Reports include links back to the original sources.
- Reports are generated locally with structured templates and source text extraction. No external AI API key is required.
