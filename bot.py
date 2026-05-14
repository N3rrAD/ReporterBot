import asyncio
import hashlib
import html
import json
import logging
import os
import random
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from email.utils import parsedate_to_datetime
from typing import Iterable
from zoneinfo import ZoneInfo

import feedparser
import trafilatura
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.error import BadRequest
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes


load_dotenv()

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("telegram").setLevel(logging.WARNING)
LOGGER = logging.getLogger("reporter_dn")

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
TIMEZONE = ZoneInfo(os.getenv("TIMEZONE", "Asia/Singapore"))
DEFAULT_DATABASE_PATH = "/tmp/reporter_bot.sqlite3" if os.getenv("VERCEL") else "reporter_bot.sqlite3"
DATABASE_PATH = os.getenv("DATABASE_PATH", DEFAULT_DATABASE_PATH)
MAX_FEED_ITEMS = int(os.getenv("MAX_FEED_ITEMS", "40"))
DAILY_WINDOW_START = os.getenv("DAILY_WINDOW_START", "08:00")
DAILY_WINDOW_END = os.getenv("DAILY_WINDOW_END", "22:00")

DEFAULT_OVERSEAS_FEEDS = [
    "https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml&category=6311",
    "https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml&category=6511",
    "https://www.straitstimes.com/news/asia/rss.xml",
    "https://www.straitstimes.com/news/world/rss.xml",
    "https://www.straitstimes.com/news/business/rss.xml",
    "https://feeds.bbci.co.uk/news/world/rss.xml",
    "https://feeds.bbci.co.uk/news/business/rss.xml",
    "https://www.aljazeera.com/xml/rss/all.xml",
    "https://rss.dw.com/rdf/rss-en-top",
    "https://www.theguardian.com/world/rss",
    "https://feeds.npr.org/1004/rss.xml",
    "https://feeds.npr.org/1125/rss.xml",
    "https://www.france24.com/en/rss",
    "https://www.france24.com/en/asia-pacific/rss",
    "https://thediplomat.com/feed/",
    "https://warontherocks.com/feed/",
]

DEFAULT_LOCAL_FEEDS = [
    "https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml&category=10416",
    "https://www.straitstimes.com/news/singapore/rss.xml",
]

OVERSEAS_FEEDS = [
    feed.strip()
    for feed in os.getenv("OVERSEAS_NEWS_FEEDS", ",".join(DEFAULT_OVERSEAS_FEEDS)).split(",")
    if feed.strip()
]
LOCAL_FEEDS = [
    feed.strip()
    for feed in os.getenv("LOCAL_NEWS_FEEDS", ",".join(DEFAULT_LOCAL_FEEDS)).split(",")
    if feed.strip()
]
NEWS_FEEDS = LOCAL_FEEDS + OVERSEAS_FEEDS

GEOPOLITICAL_TERMS = {
    "war",
    "conflict",
    "military",
    "defence",
    "defense",
    "navy",
    "air force",
    "sanctions",
    "tariff",
    "trade",
    "supply chain",
    "shipping",
    "strait",
    "south china sea",
    "taiwan",
    "china",
    "us ",
    "united states",
    "asean",
    "malaysia",
    "indonesia",
    "myanmar",
    "thailand",
    "vietnam",
    "philippines",
    "india",
    "russia",
    "ukraine",
    "middle east",
    "israel",
    "iran",
    "gaza",
    "oil",
    "gas",
    "semiconductor",
    "cyber",
    "election",
    "coup",
    "diplomat",
    "security",
}

LOCAL_RELEVANCE_TERMS = GEOPOLITICAL_TERMS | {
    "singapore",
    "government",
    "minister",
    "parliament",
    "court",
    "police",
    "scam",
    "fraud",
    "corruption",
    "housing",
    "hdb",
    "cpf",
    "mas",
    "moh",
    "mom",
    "mfa",
    "mindef",
    "spf",
    "ica",
    "lta",
    "education",
    "healthcare",
    "cost of living",
    "jobs",
    "transport",
    "security",
    "resilience",
}

HIGH_SIGNAL_OVERSEAS_TERMS = {
    "war",
    "conflict",
    "military",
    "defence",
    "defense",
    "sanctions",
    "tariff",
    "trade",
    "supply chain",
    "shipping",
    "south china sea",
    "taiwan",
    "china",
    "united states",
    "asean",
    "malaysia",
    "indonesia",
    "myanmar",
    "philippines",
    "russia",
    "ukraine",
    "middle east",
    "israel",
    "iran",
    "gaza",
    "oil",
    "gas",
    "semiconductor",
    "cyber",
    "security",
}

STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "from",
    "that",
    "this",
    "into",
    "over",
    "after",
    "before",
    "says",
    "say",
    "will",
    "amid",
    "about",
    "latest",
    "news",
    "live",
    "update",
    "updates",
}


@dataclass(frozen=True)
class NewsItem:
    title: str
    link: str
    source: str
    published: datetime
    summary: str
    content: str = ""

    @property
    def fingerprint(self) -> str:
        words = re.findall(r"[a-z0-9]+", self.title.lower())
        key_words = [word for word in words if word not in STOPWORDS and len(word) > 2]
        return hashlib.sha256(" ".join(sorted(key_words[:12])).encode()).hexdigest()[:16]

    def to_json(self) -> str:
        return json.dumps(
            {
                "title": self.title,
                "link": self.link,
                "source": self.source,
                "published": self.published.isoformat(),
                "summary": self.summary,
                "content": self.content,
            },
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, value: str) -> "NewsItem":
        data = json.loads(value)
        return cls(
            title=data["title"],
            link=data["link"],
            source=data["source"],
            published=datetime.fromisoformat(data["published"]),
            summary=data.get("summary", ""),
            content=data.get("content", ""),
        )


class ReporterStore:
    def __init__(self, path: str) -> None:
        self.path = path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS reported_issues (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    issue_key TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL,
                    source TEXT NOT NULL,
                    reported_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_reported_url ON reported_issues(url)")

    def has_seen(self, item: NewsItem) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM reported_issues WHERE issue_key = ? OR url = ? LIMIT 1",
                (item.fingerprint, item.link),
            ).fetchone()
        return row is not None

    def has_issue_key(self, issue_key: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM reported_issues WHERE issue_key = ? LIMIT 1",
                (issue_key,),
            ).fetchone()
        return row is not None

    def mark_reported(self, item: NewsItem, issue_key: str | None = None) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO reported_issues
                    (issue_key, title, url, source, reported_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    issue_key or item.fingerprint,
                    item.title,
                    item.link,
                    item.source,
                    datetime.now(TIMEZONE).isoformat(),
                ),
            )

    def count_reported(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM reported_issues").fetchone()[0])

    def set_state(self, key: str, value: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO bot_state(key, value) VALUES (?, ?)",
                (key, value),
            )

    def get_state(self, key: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM bot_state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None


STORE = ReporterStore(DATABASE_PATH)
def parse_hhmm(value: str) -> time:
    hour, minute = value.split(":", maxsplit=1)
    return time(hour=int(hour), minute=int(minute), tzinfo=TIMEZONE)


def strip_markup(value: str) -> str:
    return BeautifulSoup(value or "", "html.parser").get_text(" ", strip=True)


def parse_published(entry) -> datetime:
    raw_date = entry.get("published") or entry.get("updated") or ""
    if raw_date:
        try:
            parsed = parsedate_to_datetime(raw_date)
            return parsed.astimezone(TIMEZONE)
        except (TypeError, ValueError):
            pass
    return datetime.now(TIMEZONE)


def source_name(feed, url: str) -> str:
    title = feed.feed.get("title")
    if title:
        return strip_markup(title)
    return re.sub(r"^www\.", "", re.sub(r"^https?://", "", url).split("/")[0])


async def fetch_article_text(url: str) -> str:
    def _fetch() -> str:
        downloaded = trafilatura.fetch_url(url)
        if not downloaded:
            return ""
        extracted = trafilatura.extract(downloaded, include_comments=False, include_tables=False)
        return extracted or ""

    try:
        return await asyncio.to_thread(_fetch)
    except Exception as exc:
        LOGGER.warning("Could not extract article text from %s: %s", url, exc)
        return ""


def matches_terms(item: NewsItem, terms: Iterable[str]) -> bool:
    haystack = f"{item.title} {item.summary}".lower()
    for term in terms:
        normalized = term.strip().lower()
        if " " in normalized:
            if normalized in haystack:
                return True
        elif re.search(rf"\b{re.escape(normalized)}\b", haystack):
            return True
    return False


def is_relevant_issue(item: NewsItem, scope: str = "overseas") -> bool:
    if scope == "local":
        return matches_terms(item, LOCAL_RELEVANCE_TERMS)
    return matches_terms(item, GEOPOLITICAL_TERMS)


def issue_score(item: NewsItem, scope: str = "overseas") -> int:
    terms = LOCAL_RELEVANCE_TERMS if scope == "local" else GEOPOLITICAL_TERMS
    high_signal_terms = LOCAL_RELEVANCE_TERMS if scope == "local" else HIGH_SIGNAL_OVERSEAS_TERMS
    haystack = f"{item.title} {item.summary}".lower()
    score = 0
    for term in terms:
        normalized = term.strip().lower()
        if (" " in normalized and normalized in haystack) or re.search(rf"\b{re.escape(normalized)}\b", haystack):
            score += 3 if term in high_signal_terms else 1
    if scope == "overseas" and "singapore" in haystack:
        score += 4
    return score


def feeds_for_scope(scope: str = "overseas") -> list[str]:
    if scope == "local":
        return LOCAL_FEEDS
    if scope == "all":
        return NEWS_FEEDS
    return OVERSEAS_FEEDS


async def fetch_news_items(scope: str = "overseas") -> list[NewsItem]:
    items: list[NewsItem] = []

    for feed_url in feeds_for_scope(scope):
        try:
            feed = await asyncio.to_thread(feedparser.parse, feed_url)
            source = source_name(feed, feed_url)
            for entry in feed.entries[:MAX_FEED_ITEMS]:
                link = entry.get("link", "").strip()
                title = strip_markup(entry.get("title", "")).strip()
                if not link or not title:
                    continue
                summary = strip_markup(entry.get("summary", "") or entry.get("description", ""))
                item = NewsItem(
                    title=title,
                    link=link,
                    source=source,
                    published=parse_published(entry),
                    summary=summary,
                )
                if is_relevant_issue(item, scope=scope):
                    items.append(item)
        except Exception as exc:
            LOGGER.exception("Failed to parse feed %s: %s", feed_url, exc)

    unique: dict[str, NewsItem] = {}
    for item in items:
        unique.setdefault(item.link, item)

    return sorted(
        unique.values(),
        key=lambda item: (issue_score(item, scope), item.published),
        reverse=True,
    )


async def choose_next_issue(candidates: list[NewsItem] | None = None, scope: str = "overseas") -> NewsItem | None:
    issue_candidates = candidates or [item for item in await fetch_news_items(scope) if not STORE.has_seen(item)]
    if not issue_candidates:
        return None

    return issue_candidates[0]


async def generate_report(item: NewsItem, scope: str = "overseas") -> tuple[str, str]:
    article_text = await fetch_article_text(item.link)
    enriched_item = NewsItem(
        title=item.title,
        link=item.link,
        source=item.source,
        published=item.published,
        summary=item.summary,
        content=article_text[:8000],
    )

    return item.fingerprint, structured_report(enriched_item, scope=scope)


def extract_sentences(text: str, limit: int = 4) -> list[str]:
    compact = re.sub(r"\s+", " ", text).strip()
    if not compact:
        return []
    sentences = re.split(r"(?<=[.!?])\s+", compact)
    clean = []
    for sentence in sentences:
        sentence = sentence.strip()
        if 40 <= len(sentence) <= 360 and sentence not in clean:
            clean.append(sentence)
        if len(clean) >= limit:
            break
    return clean or [compact[:360]]


def bullet_lines(items: Iterable[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


def matched_terms(item: NewsItem, terms: Iterable[str]) -> list[str]:
    haystack = f"{item.title} {item.summary} {item.content[:2000]}".lower()
    found = []
    for term in terms:
        normalized = term.strip().lower()
        if (" " in normalized and normalized in haystack) or re.search(rf"\b{re.escape(normalized)}\b", haystack):
            found.append(term)
    return sorted(found)[:10]


def structured_report(item: NewsItem, scope: str = "overseas") -> str:
    text = item.content or item.summary or "No article text was extracted from the source."
    context_points = extract_sentences(text, limit=5)
    if scope == "local":
        signals = matched_terms(item, LOCAL_RELEVANCE_TERMS)
        signal_text = ", ".join(signals) if signals else "public interest, governance, Singapore relevance"
        return (
            f"Headline\n{item.title}\n\n"
            f"Bottom line\nThis is a local Singapore issue. The main reading lens is how it affects public trust, "
            f"institutional reliability, safety, social resilience, daily life, and government accountability.\n\n"
            f"What happened\n{bullet_lines(context_points)}\n\n"
            f"Why it was selected\nRelevant signals found: {signal_text}.\n\n"
            f"Singapore impact: governance/public trust\nAsk whether this changes confidence in agencies, enforcement standards, "
            f"professional conduct, transparency, or public accountability. If the story involves one person or one case, the key question "
            f"is whether safeguards worked and whether the response is proportionate.\n\n"
            f"Singapore impact: security/social resilience\nLook for effects on public safety, scam/cyber exposure, social cohesion, "
            f"mental-health strain, misinformation risk, or trust in official processes. The impact is stronger if many residents are affected "
            f"or if the issue touches core institutions like courts, police, healthcare, transport, schools, or finance.\n\n"
            f"Singapore impact: economy/daily life\nConsider costs to households, businesses, workers, taxpayers, service reliability, "
            f"and productivity. Even non-economic stories can matter economically if they affect manpower, compliance, public services, "
            f"consumer confidence, or operational resilience.\n\n"
            f"Possible interpretations\nBest case: this is contained and existing safeguards work. Base case: agencies review procedures "
            f"and tighten weak points. Worse case: similar cases emerge, pointing to a wider pressure point in the system.\n\n"
            f"What to watch next\nFollow court outcomes, agency statements, parliamentary questions, policy changes, enforcement data, "
            f"and whether other credible outlets report a broader pattern.\n\n"
            f"Reading caution\nThis briefing is generated from the article text and RSS metadata. Treat it as a structured reading guide, "
            f"not a final judgement on facts beyond the source.\n\n"
            f"Source\n{item.source}: {item.link}"
        )

    signals = matched_terms(item, HIGH_SIGNAL_OVERSEAS_TERMS)
    signal_text = ", ".join(signals) if signals else "overseas geopolitical or geo-economic relevance"
    return (
        f"Headline\n{item.title}\n\n"
        f"Bottom line\nThis is an overseas geopolitical or geo-economic development. The key question for Singapore is "
        f"whether it changes regional stability, major-power relations, trade conditions, energy or shipping costs, "
        f"cyber/security risk, or ASEAN diplomatic space.\n\n"
        f"What happened\n{bullet_lines(context_points)}\n\n"
        f"Why it was selected\nHigh-signal terms found: {signal_text}.\n\n"
        f"Background/context\nRead this against three recurring pressures on Singapore: dependence on open sea and air routes, exposure "
        f"to global capital and supply chains, and the need to keep diplomatic room between larger powers. The issue matters more if it "
        f"touches a major economy, military power, energy producer, strategic waterway, technology supply chain, or international rule.\n\n"
        f"Key actors and interests\nIdentify the governments, militaries, firms, groups, or institutions named in the article. Their "
        f"interests usually fall into security, domestic legitimacy, economic leverage, market access, alliance management, or diplomatic "
        f"support. Singapore's concern is whether those interests collide in a way that affects rules, markets, routes, or regional stability.\n\n"
        f"Singapore impact: defence/security\nRelevant channels include maritime security, regional military posture, cyber activity, "
        f"terrorism risk, intelligence cooperation, and defence diplomacy. The impact rises if major powers are involved, if nearby sea lanes "
        f"are affected, or if escalation changes force posture in Asia.\n\n"
        f"Singapore impact: economy/trade/supply chains\nSingapore is exposed through ports, aviation, finance, energy imports, food imports, "
        f"semiconductors, insurance costs, sanctions compliance, and investor confidence. A distant crisis can still matter if it raises oil prices, "
        f"delays shipping, moves currencies, or forces companies to reroute supply chains.\n\n"
        f"Singapore impact: diplomacy/ASEAN\nWatch whether ASEAN can respond coherently, whether Singapore has to defend principles like sovereignty "
        f"and international law, and whether pressure grows to align with one major power. Small states are most affected when rules become negotiable.\n\n"
        f"Singapore impact: society/domestic resilience\nOverseas conflicts can affect Singapore through misinformation, online polarisation, "
        f"religious or ethnic sensitivities, fundraising controversies, and pressure on social cohesion. The risk is higher when the issue is emotionally "
        f"salient to communities here.\n\n"
        f"Scenarios\nBest case: the issue is contained and diplomacy or markets stabilise. Base case: uncertainty persists but effects remain manageable. "
        f"Worst case: escalation disrupts trade, energy, finance, cyber security, or regional military stability.\n\n"
        f"What to watch next\nLook for official statements, military or naval movements, sanctions, emergency meetings, market reaction, shipping and "
        f"insurance cost changes, cyber warnings, ASEAN statements, and whether multiple reputable outlets confirm the same facts.\n\n"
        f"Reading caution\nThis briefing is generated from source text and rule-based analysis. It is meant to help you absorb the issue quickly; compare "
        f"against follow-up reporting as details develop.\n\n"
        f"Source\n{item.source}: {item.link}"
    )


async def generate_angle_report(item: NewsItem, angle: str) -> str:
    labels = {
        "defence": "defence and security",
        "economy": "economy, trade, supply chains, energy, and markets",
        "diplomacy": "diplomacy, ASEAN, great-power politics, and Singapore society",
        "simple": "plain-English summary",
    }
    label = labels.get(angle, "Singapore impact")

    article_text = item.content or await fetch_article_text(item.link)
    enriched_item = NewsItem(
        title=item.title,
        link=item.link,
        source=item.source,
        published=item.published,
        summary=item.summary,
        content=article_text[:8000],
    )
    context_points = extract_sentences(enriched_item.content or enriched_item.summary, limit=3)
    if angle == "simple":
        return (
            f"Plain-English summary\n{enriched_item.title}\n\n"
            f"What happened\n{bullet_lines(context_points)}\n\n"
            f"Why Singapore should care\nSingapore is small, open, and highly connected. Local issues can affect trust and daily life; "
            f"overseas issues can affect security, trade, diplomacy, supply chains, prices, and social cohesion.\n\n"
            f"What to remember\nFocus on who is affected, whether the issue is contained or spreading, and what decision-makers do next.\n\n"
            f"Source\n{enriched_item.source}: {enriched_item.link}"
        )

    angle_guidance = {
        "defence": (
            "Defence/security angle",
            [
                "Check whether the issue affects military posture, policing, cyber risk, maritime security, terrorism risk, or trust in security institutions.",
                "For overseas issues, impact rises when major powers, sea lanes, nearby states, or defence partnerships are involved.",
                "For local issues, impact rises when public safety, enforcement reliability, emergency readiness, or institutional trust are affected.",
            ],
            "official security statements, cyber advisories, court/enforcement outcomes, military movements, and whether the issue spreads beyond one case or location",
        ),
        "economy": (
            "Economy/trade angle",
            [
                "Check whether the issue affects prices, jobs, business confidence, energy, food, transport, finance, insurance, or compliance costs.",
                "Singapore is especially exposed through ports, aviation, finance, imported essentials, and regional supply chains.",
                "Even a political or security issue can become economic if it changes investor behaviour or operating costs.",
            ],
            "market reaction, shipping/insurance costs, oil and gas prices, company warnings, government support measures, and supply-chain rerouting",
        ),
        "diplomacy": (
            "Diplomacy/society angle",
            [
                "Check whether the issue pressures Singapore to take a position, defend international law, balance major-power relationships, or work through ASEAN.",
                "For sensitive conflicts, also watch domestic social cohesion, misinformation, and community sentiment in Singapore.",
                "Small states benefit when rules are predictable; they lose room when power politics overrides rules.",
            ],
            "MFA statements, ASEAN statements, UN votes, major-power reactions, social-media misinformation, and whether local communities are affected",
        ),
    }
    title, points, watch = angle_guidance.get(angle, (label.title(), [], "follow-up reporting from multiple reputable sources"))
    return (
        f"{title}\n{enriched_item.title}\n\n"
        f"Relevant facts from the article\n{bullet_lines(context_points)}\n\n"
        f"How to read this angle\n{bullet_lines(points)}\n\n"
        f"What to watch next\nLook for {watch}.\n\n"
        f"Source\n{enriched_item.source}: {enriched_item.link}"
    )


def main_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("Generate new issue report", callback_data="choose_scope")],
            [
                InlineKeyboardButton("Show sources", callback_data="sources"),
                InlineKeyboardButton("Stats", callback_data="stats"),
            ],
            [InlineKeyboardButton("Next scheduled report", callback_data="next")],
        ]
    )


def scope_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Local Singapore issue", callback_data="report_scope:local"),
                InlineKeyboardButton("Overseas issue", callback_data="report_scope:overseas"),
            ],
            [InlineKeyboardButton("Cancel", callback_data="menu")],
        ]
    )


def followup_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Defence angle", callback_data="angle:defence"),
                InlineKeyboardButton("Economy angle", callback_data="angle:economy"),
            ],
            [
                InlineKeyboardButton("Diplomacy angle", callback_data="angle:diplomacy"),
                InlineKeyboardButton("Simpler summary", callback_data="angle:simple"),
            ],
            [InlineKeyboardButton("Generate new issue report", callback_data="choose_scope")],
            [
                InlineKeyboardButton("Show sources", callback_data="sources"),
                InlineKeyboardButton("Stats", callback_data="stats"),
            ],
        ]
    )


async def send_long_message(context: ContextTypes.DEFAULT_TYPE, chat_id: str | int, text: str) -> None:
    safe_text = html.escape(text)
    chunks = [safe_text[i : i + 3900] for i in range(0, len(safe_text), 3900)]
    for chunk in chunks:
        await context.bot.send_message(chat_id=chat_id, text=f"<pre>{chunk}</pre>", parse_mode=ParseMode.HTML)


async def create_and_send_report(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: str | int,
    scope: str = "overseas",
) -> None:
    candidates = [item for item in await fetch_news_items(scope) if not STORE.has_seen(item)]
    if not candidates:
        await context.bot.send_message(
            chat_id=chat_id,
            text=f"I could not find a fresh unreported {scope} issue from the configured feeds yet.",
            reply_markup=main_keyboard(),
        )
        return

    attempts = 0
    while candidates and attempts < 5:
        attempts += 1
        item = await choose_next_issue(candidates[:12], scope=scope)
        if not item:
            break

        issue_key, report = await generate_report(item, scope=scope)

        candidates = [candidate for candidate in candidates if candidate.link != item.link]
        if STORE.has_issue_key(issue_key):
            LOGGER.info("Skipping already reported issue key %s from %s", issue_key, item.link)
            STORE.mark_reported(item, issue_key=f"{issue_key}-{item.fingerprint}")
            continue

        STORE.mark_reported(item, issue_key=issue_key)
        STORE.set_state("last_report_item", item.to_json())
        await send_long_message(context, chat_id, report)
        await context.bot.send_message(chat_id=chat_id, text="Want another angle?", reply_markup=followup_keyboard())
        return

    await context.bot.send_message(
        chat_id=chat_id,
        text="I found articles, but they look like issues I have already briefed you on.",
        reply_markup=main_keyboard(),
    )


def random_daily_datetime(start_from: datetime | None = None) -> datetime:
    now = start_from or datetime.now(TIMEZONE)
    start = parse_hhmm(DAILY_WINDOW_START)
    end = parse_hhmm(DAILY_WINDOW_END)
    target_date = now.date()

    start_dt = datetime.combine(target_date, start)
    end_dt = datetime.combine(target_date, end)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    if now >= end_dt:
        start_dt += timedelta(days=1)
        end_dt += timedelta(days=1)

    seconds = int((end_dt - max(now + timedelta(minutes=1), start_dt)).total_seconds())
    if seconds <= 0:
        start_dt += timedelta(days=1)
        end_dt += timedelta(days=1)
        seconds = int((end_dt - start_dt).total_seconds())
        base = start_dt
    else:
        base = max(now + timedelta(minutes=1), start_dt)

    return base + timedelta(seconds=random.randint(0, seconds))


async def scheduled_report(context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = CHAT_ID or STORE.get_state("chat_id")
    if not chat_id:
        LOGGER.info("No TELEGRAM_CHAT_ID or stored chat_id yet; skipping scheduled report.")
        schedule_next_report(context.application)
        return
    await create_and_send_report(context, chat_id, scope="overseas")
    schedule_next_report(context.application)


def schedule_next_report(application: Application) -> datetime:
    for job in application.job_queue.get_jobs_by_name("daily_random_report"):
        job.schedule_removal()

    next_run = random_daily_datetime()
    STORE.set_state("next_report_at", next_run.isoformat())
    application.job_queue.run_once(
        scheduled_report,
        when=next_run,
        name="daily_random_report",
    )
    LOGGER.info("Next report scheduled for %s", next_run.isoformat())
    return next_run


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_chat:
        STORE.set_state("chat_id", str(update.effective_chat.id))
    await update.effective_message.reply_text(
        "ReporterDN is ready. I can brief you on one fresh geopolitical issue and what it means for Singapore.",
        reply_markup=main_keyboard(),
    )


async def report_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text("Choose the kind of issue you want:", reply_markup=scope_keyboard())


async def sources_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(format_sources(), reply_markup=main_keyboard())


async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        f"Reported issues remembered: {STORE.count_reported()}",
        reply_markup=main_keyboard(),
    )


async def next_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    next_run = STORE.get_state("next_report_at") or "Not scheduled yet."
    await update.effective_message.reply_text(f"Next scheduled report: {next_run}", reply_markup=main_keyboard())


async def handle_button(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    try:
        await query.answer()
    except BadRequest as exc:
        if "Query is too old" not in str(exc):
            raise

    if query.data == "menu":
        await query.edit_message_text(
            "ReporterDN is ready. Choose what you want next.",
            reply_markup=main_keyboard(),
        )
    elif query.data in {"choose_scope", "report_now"}:
        await query.edit_message_text("Choose the kind of issue you want:", reply_markup=scope_keyboard())
    elif query.data and query.data.startswith("report_scope:"):
        scope = query.data.split(":", maxsplit=1)[1]
        await query.edit_message_text(f"Finding a fresh {scope} issue now...")
        await create_and_send_report(context, query.message.chat_id, scope=scope)
    elif query.data and query.data.startswith("angle:"):
        item_json = STORE.get_state("last_report_item")
        if not item_json:
            await query.edit_message_text(
                "I do not have a previous issue saved yet. Generate a report first.",
                reply_markup=main_keyboard(),
            )
            return
        angle = query.data.split(":", maxsplit=1)[1]
        await query.edit_message_text("Writing that angle now...")
        report = await generate_angle_report(NewsItem.from_json(item_json), angle)
        await send_long_message(context, query.message.chat_id, report)
        await context.bot.send_message(
            chat_id=query.message.chat_id,
            text="Want another angle?",
            reply_markup=followup_keyboard(),
        )
    elif query.data == "sources":
        await query.edit_message_text(format_sources(), reply_markup=main_keyboard())
    elif query.data == "stats":
        await query.edit_message_text(
            f"Reported issues remembered: {STORE.count_reported()}",
            reply_markup=main_keyboard(),
        )
    elif query.data == "next":
        next_run = STORE.get_state("next_report_at") or "Not scheduled yet."
        await query.edit_message_text(f"Next scheduled report: {next_run}", reply_markup=main_keyboard())


async def handle_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    LOGGER.exception("Unhandled bot error", exc_info=context.error)
    if isinstance(update, Update) and update.effective_chat:
        await context.bot.send_message(
            chat_id=update.effective_chat.id,
            text="Something went wrong while generating that report. Try again in a moment.",
            reply_markup=main_keyboard(),
        )


def format_sources() -> str:
    local = "\n".join(f"- {feed}" for feed in LOCAL_FEEDS)
    overseas = "\n".join(f"- {feed}" for feed in OVERSEAS_FEEDS)
    return f"Local Singapore feeds:\n{local}\n\nOverseas feeds:\n{overseas}"


def validate_config() -> None:
    missing = []
    if not BOT_TOKEN:
        missing.append("TELEGRAM_BOT_TOKEN")
    if missing:
        raise RuntimeError(f"Missing required environment values: {', '.join(missing)}")


async def post_init(application: Application) -> None:
    schedule_next_report(application)
    chat_id = CHAT_ID or STORE.get_state("chat_id")
    if chat_id:
        await application.bot.send_message(
            chat_id=chat_id,
            text="ReporterDN is online. Use the buttons below whenever you want a fresh briefing.",
            reply_markup=main_keyboard(),
        )
    else:
        LOGGER.info("Bot is online. Send /start in Telegram once so it can remember your chat ID.")


def build_application() -> Application:
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("report", report_command))
    app.add_handler(CommandHandler("sources", sources_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("next", next_command))
    app.add_handler(CallbackQueryHandler(handle_button))
    app.add_error_handler(handle_error)
    return app


def main() -> None:
    validate_config()
    asyncio.set_event_loop(asyncio.new_event_loop())
    app = build_application()
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
