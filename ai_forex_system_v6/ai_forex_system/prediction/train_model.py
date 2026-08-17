"""
prediction/train_model.py  (v2 — checkpoint + Windows compatible)
"""
import logging, pickle, os
from datetime import datetime

logger = logging.getLogger(__name__)

FEATURE_COLS = [
    "sentiment_score","sentiment_conf","direction_enc",
    "impact_weight","category_weight","surprise",
    "session_enc","wick_ratio","body_ratio","pattern_enc","impact_score",
]
TARGET_COL = "outcome"


def train(settings, force_retrain: bool = False):
    from utils.platform import models_dir
    from checkpoints.checkpoint_manager import CheckpointManager

    ckpt       = CheckpointManager("xgboost")
    model_path = str(models_dir() / "xgboost_v1.pkl")

    if not force_retrain and ckpt.xgb_trained_today():
        logger.info("XGBoost already trained today — skipping")
        return None

    try:
        from features.feature_builder import FeatureBuilder
        df = FeatureBuilder(settings).build_dataset(min_events=50)
        if df is None or df.empty or len(df) < 50:
            logger.error(f"Need 50+ samples, have {0 if df is None else len(df)}")
            return None
    except Exception as e:
        logger.error(f"Data load failed: {e}"); return None

    X = df[FEATURE_COLS].fillna(0)
    y = df[TARGET_COL] + 1

    try:
        from xgboost import XGBClassifier
    except ImportError:
        logger.error("pip install xgboost"); return None

    from sklearn.model_selection import train_test_split
    from sklearn.metrics import classification_report

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42)

    model = XGBClassifier(
        n_estimators=200, max_depth=4, learning_rate=0.05,
        subsample=0.8, colsample_bytree=0.8,
        eval_metric="mlogloss", random_state=42,
        n_jobs=2, tree_method="hist",
    )
    logger.info(f"Training XGBoost on {len(X_train)} samples...")
    model.fit(X_train, y_train, eval_set=[(X_test, y_test)], verbose=False)

    preds = model.predict(X_test)
    logger.info("\n" + classification_report(
        y_test, preds,
        target_names=["Rejection","Neutral","Confirmation"],
        zero_division=0))

    os.makedirs(str(models_dir()), exist_ok=True)
    with open(model_path, "wb") as f:
        pickle.dump({"model": model, "feature_cols": FEATURE_COLS,
                     "trained_at": datetime.utcnow().isoformat(),
                     "n_samples": len(X_train)}, f)

    logger.info(f"Saved: {model_path}")
    ckpt.mark_xgb_complete()
    return model


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    from config.settings import Settings
    from database.db_connection import init_db
    s = Settings()
    init_db(s.DATABASE_URL)
    train(s, force_retrain=True)
