"""
main.py — AI Forex Intelligence System
Full pipeline orchestrator.

Modes:
  python main.py --mode collect      # gather news + candles
  python main.py --mode analyze      # sentiment + correlations
  python main.py --mode predict      # ensemble signal (XGBoost + LSTM)
  python main.py --mode full         # everything end-to-end
  python main.py --mode backtest     # run historical backtest
  python main.py --mode train-xgb    # train XGBoost model
  python main.py --mode train-lstm   # train LSTM model
  python main.py --mode dashboard    # launch web dashboard
"""

import argparse
import logging
import os
import sys
from datetime import datetime, timezone

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler("logs/system.log"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger(__name__)

os.makedirs("logs",   exist_ok=True)
os.makedirs("models", exist_ok=True)


def run_pipeline(mode: str, args):
    from config.settings import Settings
    settings = Settings()

    if mode not in ("dashboard",):
        from database.db_connection import init_db
        init_db(settings.DATABASE_URL)

    dispatch = {
        "collect":    lambda: _collect(settings),
        "analyze":    lambda: _analyze(settings),
        "predict":    lambda: _predict(settings),
        "full":       lambda: [_collect(settings), _analyze(settings), _predict(settings)],
        "backtest":   lambda: _backtest(settings, args),
        "train-xgb":  lambda: _train_xgb(settings),
        "train-lstm": lambda: _train_lstm(settings, args),
        "dashboard":  lambda: _launch_dashboard(args),
    }

    fn = dispatch.get(mode)
    if fn:
        fn()
    else:
        logger.error(f"Unknown mode: {mode}")


def _collect(settings):
    logger.info("━━ Phase: Data Collection ━━")
    from news_collector.forex_factory import ForexFactoryCollector
    from news_collector.news_api import NewsAPICollector
    from market_data.mt5_connector import MT5Connector
    from market_data.candle_fetcher import CandleFetcher

    ff = ForexFactoryCollector(settings)
    logger.info(f"ForexFactory: {len(ff.collect())} events")

    if settings.NEWS_API_KEY:
        napi = NewsAPICollector(settings)
        logger.info(f"NewsAPI: {len(napi.collect())} articles")

    connector = MT5Connector(settings)
    fetcher   = CandleFetcher(connector)
    connected = connector.connect()

    for symbol in settings.SYMBOLS:
        for tf in settings.TIMEFRAMES:
            candles = fetcher.fetch(symbol, tf)
            logger.info(f"  {symbol} {tf}: {len(candles)} candles")

    if connected:
        connector.disconnect()


def _analyze(settings):
    logger.info("━━ Phase: Sentiment + Correlation ━━")
    from sentiment_engine.finbert_model import SentimentEngine
    from correlation.aligner import TimestampAligner
    from correlation.candle_patterns import CandlePatternDetector
    from database.db_connection import get_connection

    engine   = SentimentEngine(settings)
    aligner  = TimestampAligner(settings)
    detector = CandlePatternDetector()

    # Score unscored headlines
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT id, headline FROM news_events
                WHERE sentiment_score IS NULL
                ORDER BY timestamp DESC LIMIT 200
            """)
            rows = cur.fetchall()

    for row in rows:
        score = engine.score(row["headline"])
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE news_events
                    SET sentiment_score=%s, sentiment_dir=%s, sentiment_conf=%s
                    WHERE id=%s
                """, (score["sentiment_score"], score["direction"],
                      score["confidence"], row["id"]))
        logger.info(f"  {row['headline'][:55]}... → {score['direction']} {score['sentiment_score']:+.2f}")

    # Build correlations
    events = aligner.get_unanalyzed_events()
    logger.info(f"Correlating {len(events)} events")
    for event in events:
        for symbol in settings.SYMBOLS[:2]:
            candles  = aligner.get_candles_after_event(event, symbol=symbol)
            patterns = detector.detect(candles)
            aligner.store_correlation(event,
                {"direction": event.get("sentiment_dir", "Neutral"),
                 "sentiment_score": event.get("sentiment_score", 0)},
                candles, patterns, symbol=symbol)


def _predict(settings):
    logger.info("━━ Phase: Ensemble Prediction ━━")
    import pandas as pd
    from features.feature_builder import FeatureBuilder
    from lstm.ensemble import EnsemblePredictor
    from lstm.regime_detector import RegimeDetector
    from decision.signal_generator import SignalGenerator
    from database.db_connection import get_connection

    feature_builder = FeatureBuilder(settings)
    ensemble        = EnsemblePredictor(settings)
    regime_det      = RegimeDetector(settings)
    signal_gen      = SignalGenerator(settings)

    current_features = feature_builder.build_latest()
    if not current_features:
        logger.warning("No features — run collect + analyze first")
        return

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT ne.*, c.candle_pattern, c.wick_ratio, c.body_ratio, c.pip_move
                FROM news_events ne
                LEFT JOIN correlations c ON c.news_id=ne.id AND c.reaction_window=60
                WHERE ne.sentiment_score IS NOT NULL
                ORDER BY ne.timestamp DESC LIMIT 20
            """)
            recent_events = [dict(r) for r in cur.fetchall()]

    # Regime detection
    try:
        with get_connection() as conn:
            df = pd.read_sql("""
                SELECT time,open,high,low,close,volume FROM candles
                WHERE symbol='EURUSD' AND timeframe='H1'
                ORDER BY time DESC LIMIT 100
            """, conn)
        df["time"] = pd.to_datetime(df["time"], utc=True)
        regime = regime_det.detect(df)
        logger.info(f"Regime: {regime_det.summary(regime)}")
        if not regime["trade"]:
            logger.info(f"No trade — regime: {regime['regime']}")
            return None
        settings.MIN_PROBABILITY = regime["min_prob"]
    except Exception as e:
        logger.warning(f"Regime detection skipped: {e}")

    # Ensemble
    prediction = ensemble.predict(current_features, recent_events)
    logger.info(f"Prediction: {prediction['outcome']} ({prediction['probability']:.1%}) [{prediction['source']}]")

    signal = signal_gen.evaluate(prediction)
    logger.info(f"Signal: {signal['action']} — {signal['reason']}")

    # Store
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO predictions (model_version, probability, confidence, decision)
                VALUES (%s, %s, %s, %s)
            """, (prediction["source"], prediction["probability"],
                  prediction["confidence"], signal["action"]))
    return signal


def _backtest(settings, args):
    logger.info("━━ Phase: Backtesting ━━")
    from backtesting.run_backtest import run
    run(symbol=args.symbol, timeframe=args.tf, months=args.months,
        balance=args.balance, min_prob=args.min_prob, rr=args.rr)


def _train_xgb(settings):
    logger.info("━━ Training XGBoost ━━")
    from prediction.train_model import train
    train(settings)


def _train_lstm(settings, args):
    logger.info("━━ Training LSTM ━━")
    from lstm.train_lstm import run
    run(epochs=args.epochs, hidden=args.hidden, layers=args.layers)


def _launch_dashboard(args):
    import subprocess
    port = args.port
    logger.info(f"Dashboard → http://localhost:{port}")
    subprocess.run([sys.executable, "-m", "uvicorn",
                    "dashboard.app:app", "--host", "0.0.0.0",
                    "--port", str(port), "--reload"])


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="AI Forex Intelligence System")
    ap.add_argument("--mode", default="collect",
        choices=["collect","analyze","predict","full",
                 "backtest","train-xgb","train-lstm","dashboard"])
    ap.add_argument("--symbol",   default="EURUSD")
    ap.add_argument("--tf",       default="M5")
    ap.add_argument("--months",   type=int,   default=3)
    ap.add_argument("--balance",  type=float, default=10_000)
    ap.add_argument("--min-prob", type=float, default=0.65, dest="min_prob")
    ap.add_argument("--rr",       type=float, default=2.0)
    ap.add_argument("--epochs",   type=int,   default=50)
    ap.add_argument("--hidden",   type=int,   default=128)
    ap.add_argument("--layers",   type=int,   default=2)
    ap.add_argument("--port",     type=int,   default=8080)
    args = ap.parse_args()
    run_pipeline(args.mode, args)
