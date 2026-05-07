"""
predict.py — Repair Shop Recommender
=====================================
Uses the trained model artifacts (best_model.pkl, scaler.pkl, encoders)
to recommend the best repair shop(s) for a given user location and time.

Usage:
    python predict.py

Or import and call recommend_shops() programmatically.
"""

import json
import joblib
import numpy as np
import pandas as pd
from pathlib import Path

# ─── Paths (all .pkl files must be in the same folder as this script) ─────────
MODEL_PATH = Path("model/best_model.pkl")
SCALER_PATH = Path("model/scaler.pkl")
SHOP_ENC   = Path("model/label_encoder_shop.pkl")
CITY_ENC   = Path("model/label_encoder_city.pkl")
META_PATH  = Path("model/model_metadata.json")


# ─── Load artifacts once at module level ──────────────────────────────────────
def _load_artifacts():
    """Load model, scaler, encoders, and metadata from disk."""
    if not MODEL_PATH.exists():
        raise FileNotFoundError(
            f"Model not found at {MODEL_PATH}. "
            "Run shop_recommender.ipynb first to generate the .pkl files."
        )

    model  = joblib.load(MODEL_PATH)
    scaler = joblib.load(SCALER_PATH)
    le_shop = joblib.load(SHOP_ENC)
    le_city = joblib.load(CITY_ENC) if CITY_ENC.exists() else None

    with open(META_PATH) as f:
        meta = json.load(f)

    return model, scaler, le_shop, le_city, meta


MODEL, SCALER, LE_SHOP, LE_CITY, META = _load_artifacts()
FEATURES = META["features"]


# ─── Helper: feature engineering (mirrors the notebook) ───────────────────────
def _engineer_features(row: dict) -> pd.DataFrame:
    """
    Build the full feature vector for one candidate shop row.

    Parameters
    ----------
    row : dict with keys:
        shop_name           (str)
        shop_lat            (float)
        shop_lng            (float)
        distance_m          (float)  — straight-line / routed distance in metres
        duration_s          (float)  — free-flow travel time in seconds
        duration_in_traffic_s (float)— estimated travel time with traffic in seconds
        is_peak_hour        (int)    — 0 or 1
        hour_of_day         (int)    — 0-23
        city                (str)    — optional, 'Unknown' if not available
    """
    d = row.copy()

    # Guard against division by zero
    d["duration_s"]            = max(d.get("duration_s", 1), 1)
    d["duration_in_traffic_s"] = max(d.get("duration_in_traffic_s", 1), 1)

    # Derived features
    d["traffic_ratio"]     = d["duration_in_traffic_s"] / d["duration_s"]
    d["speed_kmh"]         = (d["distance_m"] / 1000) / (d["duration_s"] / 3600)
    d["traffic_speed_kmh"] = (d["distance_m"] / 1000) / (d["duration_in_traffic_s"] / 3600)
    d["traffic_delay_s"]   = d["duration_in_traffic_s"] - d["duration_s"]

    h = d["hour_of_day"]
    if   h < 6:  d["time_bin"] = 0
    elif h < 10: d["time_bin"] = 1
    elif h < 16: d["time_bin"] = 2
    elif h < 20: d["time_bin"] = 3
    else:        d["time_bin"] = 4

    # Encode shop name
    shop = str(d.get("shop_name", "Unknown"))
    if shop in LE_SHOP.classes_:
        d["shop_encoded"] = int(LE_SHOP.transform([shop])[0])
    else:
        d["shop_encoded"] = -1           # unseen shop → neutral fallback

    # Encode city
    city = str(d.get("city", "Unknown"))
    if LE_CITY is not None and city in LE_CITY.classes_:
        d["city_encoded"] = int(LE_CITY.transform([city])[0])
    else:
        d["city_encoded"] = 0

    return pd.DataFrame([{f: d[f] for f in FEATURES}])


def _predict_score(row: dict) -> float:
    """Return the predicted traffic score for a single candidate row (lower = better)."""
    X = _engineer_features(row)
    score = float(MODEL.predict(X)[0])
    return score


# ─── Main public API ──────────────────────────────────────────────────────────
def recommend_shops(candidates: list[dict], top_n: int = 3) -> pd.DataFrame:
    """
    Rank a list of candidate shops and return the best `top_n`.

    Parameters
    ----------
    candidates : list of dicts, each with keys:
        shop_name, shop_lat, shop_lng,
        distance_m, duration_s, duration_in_traffic_s,
        is_peak_hour, hour_of_day, city (optional)

    top_n : int — number of top recommendations to return

    Returns
    -------
    pd.DataFrame sorted by predicted_traffic_score ascending (best first).
    """
    if not candidates:
        raise ValueError("candidates list is empty.")

    rows = []
    for c in candidates:
        score = _predict_score(c)
        rows.append({
            "shop_name":             c.get("shop_name", "Unknown"),
            "city":                  c.get("city", "—"),
            "distance_m":            c.get("distance_m"),
            "duration_s":            c.get("duration_s"),
            "duration_in_traffic_s": c.get("duration_in_traffic_s"),
            "is_peak_hour":          c.get("is_peak_hour"),
            "hour_of_day":           c.get("hour_of_day"),
            "predicted_traffic_score": round(score, 2),
        })

    result = (
        pd.DataFrame(rows)
        .sort_values("predicted_traffic_score")
        .head(top_n)
        .reset_index(drop=True)
    )
    result.index += 1   # rank starts from 1
    result.index.name = "rank"
    return result


def explain_recommendation(candidate: dict) -> None:
    """Print a human-readable breakdown for a single shop candidate."""
    score = _predict_score(candidate)
    delay = candidate["duration_in_traffic_s"] - candidate["duration_s"]
    ratio = candidate["duration_in_traffic_s"] / max(candidate["duration_s"], 1)

    print(f"\n{'='*55}")
    print(f"  Shop : {candidate.get('shop_name', 'Unknown')}")
    print(f"  City : {candidate.get('city', '—')}")
    print(f"{'─'*55}")
    print(f"  Distance            : {candidate['distance_m']:,.0f} m")
    print(f"  Free-flow duration  : {candidate['duration_s']:,.0f} s  "
          f"({candidate['duration_s']/60:.1f} min)")
    print(f"  Traffic duration    : {candidate['duration_in_traffic_s']:,.0f} s  "
          f"({candidate['duration_in_traffic_s']/60:.1f} min)")
    print(f"  Traffic delay       : {delay:,.0f} s  ({delay/60:.1f} min extra)")
    print(f"  Traffic ratio       : {ratio:.2f}x")
    print(f"  Peak hour?          : {'Yes' if candidate.get('is_peak_hour') else 'No'}")
    print(f"  Hour of day         : {candidate.get('hour_of_day', '?')}:00")
    print(f"{'─'*55}")
    print(f"  Predicted Score     : {score:.2f}  (lower is better)")
    print(f"{'='*55}\n")


# ─── CLI demo ─────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    print(f"\n{'='*55}")
    print(" Repair Shop Recommender")
    print(f" Model  : {META.get('model_name', 'XGBoost')}")
    print(f" Test R²: {META.get('test_r2', 'N/A')}   MAE: {META.get('test_mae', 'N/A')}")
    print(f"{'='*55}")

    # ── Demo: list of nearby shop candidates ──────────────────────────────────
    # In production, this list would come from your API / database query.
    # Each dict represents one candidate shop with routing information.

    sample_candidates = [
        {
            "shop_name": "RapidFix Garage",
            "shop_lat": 22.474372, "shop_lng": 88.376138,
            "distance_m": 1489, "duration_s": 152, "duration_in_traffic_s": 168,
            "is_peak_hour": 0, "hour_of_day": 13, "city": "Kolkata",
        },
        {
            "shop_name": "RapidFix Garage",
            "shop_lat": 22.471738, "shop_lng": 88.406599,
            "distance_m": 7330, "duration_s": 2420, "duration_in_traffic_s": 4290,
            "is_peak_hour": 1, "hour_of_day": 17, "city": "Kolkata",
        },
        {
            "shop_name": "CEAT Shoppe",
            "shop_lat": 22.454135, "shop_lng": 88.334788,
            "distance_m": 13365, "duration_s": 2807, "duration_in_traffic_s": 3218,
            "is_peak_hour": 1, "hour_of_day": 10, "city": "Kolkata",
        },
        {
            "shop_name": "Xpression Auto",
            "shop_lat": 22.470098, "shop_lng": 88.353678,
            "distance_m": 10723, "duration_s": 1982, "duration_in_traffic_s": 3320,
            "is_peak_hour": 1, "hour_of_day": 9, "city": "Kolkata",
        },
        {
            "shop_name": "Bosch Car Service",
            "shop_lat": 22.565100, "shop_lng": 88.370100,
            "distance_m": 4500, "duration_s": 720, "duration_in_traffic_s": 850,
            "is_peak_hour": 0, "hour_of_day": 14, "city": "Kolkata",
        },
    ]

    print("\n📍 Evaluating candidates...\n")

    # ── Get ranked recommendations ─────────────────────────────────────────
    recommendations = recommend_shops(sample_candidates, top_n=3)
    print("🏆 Top Recommended Shops:\n")
    print(recommendations.to_string())

    # ── Explain the top pick ───────────────────────────────────────────────
    top_pick_name = recommendations.iloc[0]["shop_name"]
    top_pick_data = next(
        c for c in sample_candidates if c["shop_name"] == top_pick_name
    )
    print("\n📊 Detailed breakdown for top recommendation:")
    explain_recommendation(top_pick_data)