"""
database/db_connection.py — PostgreSQL connection management and schema init.
"""

import logging
import psycopg2
from psycopg2.extras import RealDictCursor
from contextlib import contextmanager

logger = logging.getLogger(__name__)

_connection_url: str = ""


def init_db(database_url: str):
    """Initialize the database — create tables if they don't exist."""
    global _connection_url
    _connection_url = database_url
    _create_tables()
    logger.info("Database initialized")


@contextmanager
def get_connection():
    """Context manager: yields a psycopg2 connection."""
    conn = psycopg2.connect(_connection_url, cursor_factory=RealDictCursor)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _create_tables():
    schema = """
    CREATE TABLE IF NOT EXISTS news_events (
        id              SERIAL PRIMARY KEY,
        headline        TEXT NOT NULL,
        timestamp       TIMESTAMPTZ NOT NULL,
        currency        VARCHAR(10),
        impact          VARCHAR(10),
        category        VARCHAR(50),
        actual          VARCHAR(20),
        forecast        VARCHAR(20),
        previous        VARCHAR(20),
        source          VARCHAR(50),
        sentiment_score FLOAT,
        sentiment_dir   VARCHAR(20),
        sentiment_conf  FLOAT,
        created_at      TIMESTAMPTZ DEFAULT NOW()
    );

    CREATE TABLE IF NOT EXISTS candles (
        id          BIGSERIAL PRIMARY KEY,
        symbol      VARCHAR(10) NOT NULL,
        timeframe   VARCHAR(5)  NOT NULL,
        time        TIMESTAMPTZ NOT NULL,
        open        FLOAT NOT NULL,
        high        FLOAT NOT NULL,
        low         FLOAT NOT NULL,
        close       FLOAT NOT NULL,
        volume      BIGINT,
        UNIQUE (symbol, timeframe, time)
    );

    CREATE TABLE IF NOT EXISTS correlations (
        id              SERIAL PRIMARY KEY,
        news_id         INTEGER REFERENCES news_events(id),
        symbol          VARCHAR(10),
        timeframe       VARCHAR(5),
        reaction_window INTEGER,
        pip_move        FLOAT,
        direction       VARCHAR(10),
        candle_pattern  VARCHAR(50),
        wick_ratio      FLOAT,
        body_ratio      FLOAT,
        outcome         VARCHAR(20),
        created_at      TIMESTAMPTZ DEFAULT NOW()
    );

    CREATE TABLE IF NOT EXISTS predictions (
        id              SERIAL PRIMARY KEY,
        news_id         INTEGER REFERENCES news_events(id),
        model_version   VARCHAR(20),
        symbol          VARCHAR(10),
        probability     FLOAT,
        expected_move   FLOAT,
        direction       VARCHAR(10),
        confidence      FLOAT,
        decision        VARCHAR(20),
        actual_outcome  VARCHAR(20),
        created_at      TIMESTAMPTZ DEFAULT NOW()
    );

    CREATE TABLE IF NOT EXISTS trades (
        id              SERIAL PRIMARY KEY,
        prediction_id   INTEGER REFERENCES predictions(id),
        symbol          VARCHAR(10),
        direction       VARCHAR(5),
        lot_size        FLOAT,
        entry_price     FLOAT,
        stop_loss       FLOAT,
        take_profit     FLOAT,
        open_time       TIMESTAMPTZ,
        close_time      TIMESTAMPTZ,
        close_price     FLOAT,
        pnl_pips        FLOAT,
        status          VARCHAR(20) DEFAULT 'open',
        created_at      TIMESTAMPTZ DEFAULT NOW()
    );

    CREATE INDEX IF NOT EXISTS idx_news_timestamp ON news_events(timestamp);
    CREATE INDEX IF NOT EXISTS idx_candles_symbol_time ON candles(symbol, timeframe, time);
    CREATE INDEX IF NOT EXISTS idx_correlations_news ON correlations(news_id);
    """
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(schema)
    logger.info("Schema ready")
