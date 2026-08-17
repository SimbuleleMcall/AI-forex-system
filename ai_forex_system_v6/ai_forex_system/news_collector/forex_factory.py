"""
news_collector/forex_factory.py
Scrapes the ForexFactory economic calendar and stores events to DB.
"""

import logging
import requests
from bs4 import BeautifulSoup
from datetime import datetime, timezone
from typing import List, Dict
from database.db_connection import get_connection

logger = logging.getLogger(__name__)

# Map FF impact icons → string labels
IMPACT_MAP = {
    "icon--ff-impact-red":    "High",
    "icon--ff-impact-orange": "Medium",
    "icon--ff-impact-yellow": "Low",
    "icon--ff-impact-gray":   "None",
}


class ForexFactoryCollector:
    def __init__(self, settings):
        self.url     = settings.FOREX_FACTORY_URL
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (compatible; AiForexBot/1.0)"
        })

    def collect(self) -> List[Dict]:
        """Fetch today's calendar and return list of event dicts."""
        try:
            resp = self.session.get(self.url, timeout=15)
            resp.raise_for_status()
            events = self._parse(resp.text)
            self._store(events)
            return events
        except Exception as e:
            logger.error(f"ForexFactory collection failed: {e}")
            return []

    def _parse(self, html: str) -> List[Dict]:
        soup   = events = []
        soup   = BeautifulSoup(html, "html.parser")
        events = []
        rows   = soup.select("tr.calendar__row")

        current_date = datetime.now(timezone.utc).date()

        for row in rows:
            try:
                # Date column (carries date only on first row of a date)
                date_cell = row.select_one(".calendar__cell.calendar__date span")
                if date_cell and date_cell.text.strip():
                    pass  # update current_date if multi-day calendar

                time_cell     = row.select_one(".calendar__cell.calendar__time")
                currency_cell = row.select_one(".calendar__cell.calendar__currency")
                impact_cell   = row.select_one(".calendar__cell.calendar__impact span")
                event_cell    = row.select_one(".calendar__cell.calendar__event")
                actual_cell   = row.select_one(".calendar__cell.calendar__actual")
                forecast_cell = row.select_one(".calendar__cell.calendar__forecast")
                previous_cell = row.select_one(".calendar__cell.calendar__previous")

                if not event_cell:
                    continue

                # Resolve impact from CSS class
                impact = "None"
                if impact_cell:
                    for cls, label in IMPACT_MAP.items():
                        if cls in impact_cell.get("class", []):
                            impact = label
                            break

                time_str  = time_cell.text.strip()  if time_cell  else "00:00"
                timestamp = _parse_time(current_date, time_str)

                events.append({
                    "headline": event_cell.text.strip(),
                    "timestamp": timestamp,
                    "currency": currency_cell.text.strip() if currency_cell else "",
                    "impact":   impact,
                    "actual":   actual_cell.text.strip()   if actual_cell   else "",
                    "forecast": forecast_cell.text.strip() if forecast_cell else "",
                    "previous": previous_cell.text.strip() if previous_cell else "",
                    "source":   "forexfactory",
                })
            except Exception as e:
                logger.debug(f"Row parse error: {e}")

        return events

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
        logger.info(f"Stored {len(events)} ForexFactory events")


def _parse_time(date, time_str: str):
    """Combine a date and 'HH:MM am/pm' string into a UTC datetime."""
    try:
        naive = datetime.strptime(f"{date} {time_str}", "%Y-%m-%d %I:%M%p")
        return naive.replace(tzinfo=timezone.utc)
    except Exception:
        return datetime.now(timezone.utc)
