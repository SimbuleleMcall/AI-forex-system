"""
news_collector/news_api.py
Pulls forex-related headlines from NewsAPI.org and stores them.
"""

import logging
import requests
from datetime import datetime, timezone, timedelta
from typing import List, Dict
from database.db_connection import get_connection

logger = logging.getLogger(__name__)

FOREX_KEYWORDS = [
    "Federal Reserve", "ECB", "Bank of England", "inflation",
    "CPI", "NFP", "interest rate", "GDP", "unemployment",
    "EUR/USD", "GBP/USD", "USD/JPY", "forex", "currency"
]

CURRENCY_MAP = {
    "Federal Reserve": "USD", "Fed":   "USD", "FOMC":  "USD",
    "ECB":             "EUR", "euro":  "EUR",
    "Bank of England": "GBP", "BOE":   "GBP",
    "BOJ":             "JPY", "yen":   "JPY",
    "RBA":             "AUD", "aussie":"AUD",
}


class NewsAPICollector:
    BASE_URL = "https://newsapi.org/v2/everything"

    def __init__(self, settings):
        self.api_key = settings.NEWS_API_KEY
        self.session = requests.Session()

    def collect(self, hours_back: int = 24) -> List[Dict]:
        """Fetch recent forex headlines from NewsAPI."""
        if not self.api_key:
            logger.warning("NEWS_API_KEY not set — skipping")
            return []

        from_dt = (datetime.now(timezone.utc) - timedelta(hours=hours_back)).isoformat()
        query   = " OR ".join(f'"{kw}"' for kw in FOREX_KEYWORDS[:6])

        params = {
            "q":        query,
            "from":     from_dt,
            "sortBy":   "publishedAt",
            "language": "en",
            "apiKey":   self.api_key,
            "pageSize": 100,
        }

        try:
            resp = self.session.get(self.BASE_URL, params=params, timeout=10)
            resp.raise_for_status()
            articles = resp.json().get("articles", [])
            events   = [self._parse_article(a) for a in articles if a.get("title")]
            self._store(events)
            return events
        except Exception as e:
            logger.error(f"NewsAPI collection failed: {e}")
            return []

    def _parse_article(self, article: dict) -> Dict:
        headline = article.get("title", "")
        pub_at   = article.get("publishedAt", "")
        try:
            timestamp = datetime.fromisoformat(pub_at.replace("Z", "+00:00"))
        except Exception:
            timestamp = datetime.now(timezone.utc)

        currency = _infer_currency(headline)
        return {
            "headline":  headline,
            "timestamp": timestamp,
            "currency":  currency,
            "impact":    "Medium",
            "actual":    "",
            "forecast":  "",
            "previous":  "",
            "source":    "newsapi",
        }

    def _store(self, events: List[Dict]):
        sql = """
        INSERT INTO news_events
            (headline, timestamp, currency, impact, actual, forecast, previous, source)
        VALUES
            (%(headline)s, %(timestamp)s, %(currency)s, %(impact)s,
             %(actual)s, %(forecast)s, %(previous)s, %(source)s)
        ON CONFLICT DO NOTHING
        """
        with get_connection() as conn:
            with conn.cursor() as cur:
                for e in events:
                    cur.execute(sql, e)
        logger.info(f"Stored {len(events)} NewsAPI articles")


def _infer_currency(text: str) -> str:
    text_lower = text.lower()
    for keyword, currency in CURRENCY_MAP.items():
        if keyword.lower() in text_lower:
            return currency
    return "USD"  # default
