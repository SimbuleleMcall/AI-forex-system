"""
config/settings.py — Central configuration for all modules.
Load sensitive values from environment variables or .env file.
"""

import os
from dataclasses import dataclass, field
from typing import List
from dotenv import load_dotenv

load_dotenv()


@dataclass
class Settings:
    # ── Database ───────────────────────────────────────────────
    DATABASE_URL: str = os.getenv(
        "DATABASE_URL",
        "postgresql://forex_user:forex_pass@localhost:5432/ai_forex"
    )

    # ── MT5 ────────────────────────────────────────────────────
    MT5_LOGIN: int = int(os.getenv("MT5_LOGIN", "0"))
    MT5_PASSWORD: str = os.getenv("MT5_PASSWORD", "")
    MT5_SERVER: str = os.getenv("MT5_SERVER", "")

    # ── News APIs ──────────────────────────────────────────────
    NEWS_API_KEY: str = os.getenv("NEWS_API_KEY", "")
    FOREX_FACTORY_URL: str = "https://www.forexfactory.com/calendar.php"

    # ── Trading universe ───────────────────────────────────────
    SYMBOLS: List[str] = field(default_factory=lambda: [
        "EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD"
    ])

    TIMEFRAMES: List[str] = field(default_factory=lambda: [
        "M1", "M5", "M15", "H1", "H4"
    ])

    # ── Sentiment engine ───────────────────────────────────────
    FINBERT_MODEL: str = "ProsusAI/finbert"
    SENTIMENT_BATCH_SIZE: int = 16

    # ── News impact weights ────────────────────────────────────
    IMPACT_WEIGHTS: dict = field(default_factory=lambda: {
        "High":   10,
        "Medium": 5,
        "Low":    2,
    })

    # ── News category weights ──────────────────────────────────
    CATEGORY_WEIGHTS: dict = field(default_factory=lambda: {
        "Interest Rate":  10,
        "CPI":            9,
        "NFP":            9,
        "GDP":            7,
        "Retail Sales":   6,
        "PMI":            6,
        "Trade Balance":  5,
        "Political":      4,
        "Other":          2,
    })

    # ── Prediction thresholds ──────────────────────────────────
    MIN_PROBABILITY:  float = 0.65
    MIN_CONFIDENCE:   float = 0.70
    MAX_SPREAD_PIPS:  float = 3.0

    # ── Candle windows (minutes after news) ───────────────────
    REACTION_WINDOWS: List[int] = field(default_factory=lambda: [
        5, 15, 30, 60, 240
    ])

    # ── Logging ────────────────────────────────────────────────
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO")
    LOG_DIR:   str = "logs"

    # ── Model paths ────────────────────────────────────────────
    MODEL_DIR: str = "models"
    MODEL_FILE: str = "models/xgboost_v1.pkl"
