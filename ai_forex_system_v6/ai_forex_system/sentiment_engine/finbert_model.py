"""
sentiment_engine/finbert_model.py
Wraps HuggingFace FinBERT for financial sentiment scoring.
Falls back to VADER when FinBERT is unavailable (no GPU / cold start).
"""

import logging
from typing import Dict

logger = logging.getLogger(__name__)


class SentimentEngine:
    def __init__(self, settings):
        self.model_name = settings.FINBERT_MODEL
        self.batch_size = settings.SENTIMENT_BATCH_SIZE
        self._pipeline  = None
        self._vader     = None
        self._load()

    def _load(self):
        """Attempt to load FinBERT; fall back to VADER."""
        try:
            from transformers import pipeline
            self._pipeline = pipeline(
                "text-classification",
                model=self.model_name,
                tokenizer=self.model_name,
                top_k=None,
            )
            logger.info(f"FinBERT loaded: {self.model_name}")
        except Exception as e:
            logger.warning(f"FinBERT unavailable ({e}) — falling back to VADER")
            self._load_vader()

    def _load_vader(self):
        try:
            from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
            self._vader = SentimentIntensityAnalyzer()
            logger.info("VADER loaded as fallback")
        except Exception as e:
            logger.error(f"VADER also unavailable: {e}")

    # ── Public API ─────────────────────────────────────────────
    def score(self, text: str) -> Dict:
        """
        Score a single headline.

        Returns:
            {
                "sentiment_score": float,   # -1 (bearish) → +1 (bullish)
                "direction":       str,     # "Bullish USD" / "Bearish EUR" / "Neutral"
                "confidence":      float,   # 0–1
                "raw_label":       str,     # "positive" / "negative" / "neutral"
            }
        """
        if self._pipeline:
            return self._score_finbert(text)
        elif self._vader:
            return self._score_vader(text)
        else:
            return self._null_score()

    def score_batch(self, texts: list) -> list:
        """Score a batch of headlines. Returns list of score dicts."""
        return [self.score(t) for t in texts]

    # ── FinBERT path ──────────────────────────────────────────
    def _score_finbert(self, text: str) -> Dict:
        # FinBERT returns labels: "positive", "negative", "neutral"
        results = self._pipeline(text[:512])[0]
        scores  = {r["label"].lower(): r["score"] for r in results}

        pos = scores.get("positive", 0.0)
        neg = scores.get("negative", 0.0)
        neu = scores.get("neutral",  0.0)

        # Normalize to -1..+1
        sentiment_score = round(pos - neg, 4)
        confidence      = round(max(pos, neg, neu), 4)

        if pos > neg and pos > neu:
            raw_label = "positive"
            direction = "Bullish"
        elif neg > pos and neg > neu:
            raw_label = "negative"
            direction = "Bearish"
        else:
            raw_label = "neutral"
            direction = "Neutral"

        return {
            "sentiment_score": sentiment_score,
            "direction":       direction,
            "confidence":      confidence,
            "raw_label":       raw_label,
        }

    # ── VADER path ────────────────────────────────────────────
    def _score_vader(self, text: str) -> Dict:
        vs   = self._vader.polarity_scores(text)
        comp = vs["compound"]

        if comp >= 0.05:
            raw_label = "positive"
            direction = "Bullish"
        elif comp <= -0.05:
            raw_label = "negative"
            direction = "Bearish"
        else:
            raw_label = "neutral"
            direction = "Neutral"

        return {
            "sentiment_score": round(comp, 4),
            "direction":       direction,
            "confidence":      round(abs(comp), 4),
            "raw_label":       raw_label,
        }

    def _null_score(self) -> Dict:
        return {"sentiment_score": 0.0, "direction": "Neutral", "confidence": 0.0, "raw_label": "neutral"}
