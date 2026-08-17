"""
dashboard/app.py
FastAPI backend + static dashboard for monitoring the AI Forex system.
Run: uvicorn dashboard.app:app --host 0.0.0.0 --port 8080 --reload
"""

from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import json
from datetime import datetime, timezone, timedelta

from database.db_connection import get_connection

app = FastAPI(title="AI Forex Sentiment System", version="1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.get("/", response_class=HTMLResponse)
def root():
    with open("dashboard/index.html") as f:
        return f.read()


@app.get("/api/stats")
def get_stats():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) as n FROM news_events")
            news_count = cur.fetchone()["n"]
            cur.execute("SELECT COUNT(*) as n FROM candles")
            candle_count = cur.fetchone()["n"]
            cur.execute("SELECT COUNT(*) as n FROM correlations")
            corr_count = cur.fetchone()["n"]
            cur.execute("SELECT COUNT(*) as n FROM trades WHERE status='open'")
            open_trades = cur.fetchone()["n"]
            cur.execute("""
                SELECT ROUND(AVG(CASE WHEN outcome='confirmation' THEN 1.0 ELSE 0.0 END)*100, 1) as wr
                FROM correlations WHERE outcome != 'neutral'
            """)
            win_rate = cur.fetchone()["wr"] or 0.0

    return {
        "news_events":   news_count,
        "candles":       candle_count,
        "correlations":  corr_count,
        "open_trades":   open_trades,
        "win_rate":      float(win_rate),
        "timestamp":     datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/news/recent")
def get_recent_news(limit: int = 20):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT headline, timestamp, currency, impact,
                       sentiment_score, sentiment_dir, sentiment_conf
                FROM news_events
                WHERE sentiment_score IS NOT NULL
                ORDER BY timestamp DESC
                LIMIT %s
            """, (limit,))
            rows = cur.fetchall()
    return [dict(r) for r in rows]


@app.get("/api/correlations/summary")
def get_correlation_summary():
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT candle_pattern,
                       COUNT(*) as count,
                       ROUND(AVG(pip_move), 2) as avg_pip_move,
                       ROUND(AVG(CASE WHEN outcome='confirmation' THEN 1.0 ELSE 0.0 END)*100, 1) as confirm_rate
                FROM correlations
                GROUP BY candle_pattern
                ORDER BY count DESC
                LIMIT 10
            """)
            rows = cur.fetchall()
    return [dict(r) for r in rows]


@app.get("/api/predictions/recent")
def get_recent_predictions(limit: int = 10):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT p.*, ne.headline
                FROM predictions p
                JOIN news_events ne ON ne.id = p.news_id
                ORDER BY p.created_at DESC
                LIMIT %s
            """, (limit,))
            rows = cur.fetchall()
    return [dict(r) for r in rows]


@app.get("/api/trades/history")
def get_trade_history(limit: int = 50):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT * FROM trades ORDER BY created_at DESC LIMIT %s
            """, (limit,))
            rows = cur.fetchall()
    return [dict(r) for r in rows]
