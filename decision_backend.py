"""
DRONACHARYA - Harvest Decision backend
======================================

Problem this module addresses
-----------------------------
A farmer can grow a crop well and still lose money to spoilage, storage,
transport, timing or market volatility, because crop-condition, storage,
logistics, price and spoilage signals normally live in different places and
never meet at the moment of the *sell / store / transport / process* decision.

This module connects those signals in one engine. For a lot of produce it:

  1. turns crop condition + storage conditions + weather into a daily
     spoilage rate and a "safe holding window";
  2. prices four actions on the same basis (net rupees after spoilage,
     storage, transport, fees and cost of capital):
        SELL      - sell at the local market now
        TRANSPORT - haul to a better, distant market
        STORE     - hold and sell later (best holding period is searched)
        PROCESS   - add value (milling, pulping, dehydration, ...)
  3. ranks them by risk-adjusted value for the user's role (farmer,
     aggregator, warehouse, supply-chain operator), and explains the ranking
     with signal statuses, money-leak breakdown, break-even triggers and an
     action plan.

All agronomic / logistics coefficients below are ILLUSTRATIVE planning
defaults, not official figures. Every default that was used instead of a
user-supplied value is reported back in ``assumptions`` so nothing is hidden.
Replace the tables with state-level or sensor data as it becomes available.

Routes
------
    GET  /harvest-decision            page
    GET  /api/decision/reference      crops, storage types, transport modes, roles
    POST /api/decision/analyze        one lot  -> ranked options + explanation
    POST /api/decision/portfolio      many lots -> prioritised action queue
    GET  /api/decision/history        this user's saved runs
    GET  /api/decision/history/<id>   one saved run
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone

from flask import Blueprint, jsonify, redirect, render_template, request, session, url_for

import geniffy_memory
from database import get_connection

decision_bp = Blueprint("decision", __name__)

# ---------------------------------------------------------------------------
# Reference tables (illustrative planning defaults)
# ---------------------------------------------------------------------------
# base_loss: % of lot lost per day at reference conditions (25 C, ~65% RH, sound
#   produce, dry warehouse-like air).  sigma_m: typical monthly price volatility.
#   drift_m: typical post-harvest price drift per month.  proc_*: value-add path.
CROPS = {
    "wheat":     {"label": "Wheat",     "kind": "grain",      "base_loss": 0.03, "sigma_m": 0.04, "drift_m": 0.015, "safe_moisture": 12, "cold_temp": 15, "ideal_rh": 60, "transit_handling": 0.010,
                  "proc_name": "Milling to atta/flour", "proc_mult": 1.12, "proc_cost": 120, "proc_lag": 3},
    "rice":      {"label": "Rice (paddy)", "kind": "grain",   "base_loss": 0.02, "sigma_m": 0.04, "drift_m": 0.012, "safe_moisture": 14, "cold_temp": 15, "ideal_rh": 65, "transit_handling": 0.010,
                  "proc_name": "Milling / polishing", "proc_mult": 1.10, "proc_cost": 150, "proc_lag": 4},
    "maize":     {"label": "Maize",     "kind": "grain",      "base_loss": 0.05, "sigma_m": 0.07, "drift_m": 0.010, "safe_moisture": 13, "cold_temp": 15, "ideal_rh": 60, "transit_handling": 0.012,
                  "proc_name": "Drying + grading for feed/industry", "proc_mult": 1.08, "proc_cost": 110, "proc_lag": 3},
    "pulses":    {"label": "Pulses",    "kind": "grain",      "base_loss": 0.04, "sigma_m": 0.06, "drift_m": 0.015, "safe_moisture": 10, "cold_temp": 15, "ideal_rh": 60, "transit_handling": 0.010,
                  "proc_name": "Dal milling", "proc_mult": 1.25, "proc_cost": 220, "proc_lag": 4},
    "cotton":    {"label": "Cotton",    "kind": "fibre",      "base_loss": 0.01, "sigma_m": 0.06, "drift_m": 0.008, "safe_moisture": 8,  "cold_temp": 20, "ideal_rh": 55, "transit_handling": 0.008,
                  "proc_name": "Ginning", "proc_mult": 1.08, "proc_cost": 160, "proc_lag": 5},
    "sugarcane": {"label": "Sugarcane", "kind": "perishable", "base_loss": 0.80, "sigma_m": 0.02, "drift_m": 0.000, "safe_moisture": None, "cold_temp": 20, "ideal_rh": 80, "transit_handling": 0.015,
                  "proc_name": "Crushing to jaggery / khandsari", "proc_mult": 1.25, "proc_cost": 180, "proc_lag": 1},
    "potato":    {"label": "Potato",    "kind": "tuber",      "base_loss": 0.12, "sigma_m": 0.14, "drift_m": 0.025, "safe_moisture": None, "cold_temp": 4,  "ideal_rh": 90, "transit_handling": 0.020,
                  "proc_name": "Chips / flakes processing", "proc_mult": 1.60, "proc_cost": 600, "proc_lag": 2},
    "onion":     {"label": "Onion",     "kind": "tuber",      "base_loss": 0.15, "sigma_m": 0.18, "drift_m": 0.030, "safe_moisture": None, "cold_temp": 2,  "ideal_rh": 70, "transit_handling": 0.020,
                  "proc_name": "Dehydration / flakes", "proc_mult": 1.90, "proc_cost": 900, "proc_lag": 2},
    "tomato":    {"label": "Tomato",    "kind": "perishable", "base_loss": 1.80, "sigma_m": 0.30, "drift_m": 0.000, "safe_moisture": None, "cold_temp": 12, "ideal_rh": 90, "transit_handling": 0.030,
                  "proc_name": "Pulp / puree / sauce", "proc_mult": 1.50, "proc_cost": 450, "proc_lag": 1},
}

# loss multiplier, default temp C, default RH %, default cost Rs/qtl/month
STORAGE = {
    "none":         {"label": "No storage available",        "loss": None, "temp": 30, "rh": 70, "cost": 0},
    "open_yard":    {"label": "Open yard / tarpaulin",       "loss": 1.8,  "temp": 31, "rh": 72, "cost": 0},
    "farm_shed":    {"label": "Farm shed / on-farm store",   "loss": 0.8,  "temp": 29, "rh": 68, "cost": 5},
    "warehouse":    {"label": "Dry warehouse",               "loss": 0.5,  "temp": 27, "rh": 62, "cost": 25},
    "cold_storage": {"label": "Cold storage",                "loss": 0.15, "temp": None, "rh": None, "cost": 30},
}

# capacity qtl per trip, Rs per km (one way), cold-chain loss factor
TRANSPORT = {
    "tempo":  {"label": "Tempo / mini truck", "capacity": 25,  "rate": 16, "loss": 1.0},
    "truck":  {"label": "Truck (10 t)",       "capacity": 100, "rate": 30, "loss": 1.0},
    "reefer": {"label": "Refrigerated truck", "capacity": 100, "rate": 48, "loss": 0.25},
}

GRADE_FACTOR = {"A": 1.00, "B": 0.94, "C": 0.85}

PERSONAS = {
    "farmer":     {"label": "Farmer",                     "risk_aversion": 0.55},
    "aggregator": {"label": "Aggregator / trader",        "risk_aversion": 0.30},
    "warehouse":  {"label": "Warehouse operator",         "risk_aversion": 0.25},
    "operator":   {"label": "Supply-chain operator",      "risk_aversion": 0.35},
}

ACTION_LABELS = {
    "farmer":     {"SELL": "Sell locally now",        "TRANSPORT": "Take it to a better market", "STORE": "Store and sell later",        "PROCESS": "Process for higher value"},
    "aggregator": {"SELL": "Clear at local price",    "TRANSPORT": "Re-route to higher-price market", "STORE": "Hold inventory",         "PROCESS": "Send for value-add processing"},
    "warehouse":  {"SELL": "Release / dispatch now",  "TRANSPORT": "Dispatch to distant buyer",  "STORE": "Keep in storage",              "PROCESS": "Divert to processing"},
    "operator":   {"SELL": "Clear locally",           "TRANSPORT": "Move to distant market",     "STORE": "Hold in the chain",            "PROCESS": "Route to processing"},
}

HOLD_DAYS = (3, 7, 10, 14, 21, 30, 45, 60, 75, 90, 120, 150, 180)
Z_P10 = 1.28  # one-sided 10th-percentile multiplier on price volatility


# ---------------------------------------------------------------------------
# Input handling
# ---------------------------------------------------------------------------

def _num(payload, key, default=None, low=None, high=None, label=None):
    """Read an optional number. Returns (value, was_supplied)."""
    raw = payload.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default, False
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{label or key} must be a number.")
    if math.isnan(value) or math.isinf(value):
        raise ValueError(f"{label or key} must be a finite number.")
    if low is not None and value < low:
        raise ValueError(f"{label or key} must be at least {low:g}.")
    if high is not None and value > high:
        raise ValueError(f"{label or key} must be at most {high:g}.")
    return value, True


def _bool(payload, key, default=False):
    raw = payload.get(key, default)
    if isinstance(raw, str):
        return raw.strip().lower() in ("1", "true", "yes", "on")
    return bool(raw)


def parse_inputs(payload):
    """Validate a request payload and return a normalised context dict."""
    assumptions = []  # (field, value, reason) for every default we had to use

    def note(field, value, reason):
        assumptions.append({"field": field, "value": value, "reason": reason})

    persona = str(payload.get("persona", "farmer")).lower()
    if persona not in PERSONAS:
        raise ValueError(f"Unknown role '{persona}'.")

    crop = str(payload.get("crop", "")).lower()
    if crop not in CROPS:
        raise ValueError("Choose a crop from the list.")
    profile = CROPS[crop]

    qty, _ = _num(payload, "quantityQtl", None, 0.1, 1_000_000, "Quantity (quintals)")
    if qty is None:
        raise ValueError("Quantity (quintals) is required.")

    price, price_given = _num(payload, "currentPrice", None, 1, 1_000_000, "Current local price")
    live = {"used": False, "sources": []}
    if price is None and _bool(payload, "useLiveSignals"):
        price = _live_price(payload, live)
        price_given = price is not None
    if price is None:
        raise ValueError("Current local price (Rs per quintal) is required.")

    grade = str(payload.get("grade", "B")).upper()
    if grade not in GRADE_FACTOR:
        grade = "B"
        note("grade", "B", "Grade not recognised; assumed B.")

    moisture, got = _num(payload, "moisturePct", None, 0, 100, "Moisture %")
    if not got and profile["safe_moisture"] is not None:
        moisture = profile["safe_moisture"]
        note("moisturePct", moisture, "Not measured; assumed at the safe level for this crop.")
    damage, got = _num(payload, "damagePct", 3.0, 0, 100, "Visible damage %")
    if not got:
        note("damagePct", damage, "Not measured; assumed 3% visible damage.")
    days_since, got = _num(payload, "daysSinceHarvest", 2.0, 0, 365, "Days since harvest")
    if not got:
        note("daysSinceHarvest", days_since, "Not provided; assumed 2 days.")

    storage_type = str(payload.get("storageType", "none")).lower()
    if storage_type not in STORAGE:
        raise ValueError("Unknown storage type.")
    sto = STORAGE[storage_type]
    cold = storage_type == "cold_storage"
    temp, got = _num(payload, "storageTempC", None, -10, 60, "Storage temperature")
    if not got:
        temp = profile["cold_temp"] if cold else sto["temp"]
        note("storageTempC", temp, "No sensor reading; used a typical value for this storage type.")
    rh, got = _num(payload, "storageHumidityPct", None, 0, 100, "Storage humidity")
    if not got:
        rh = profile["ideal_rh"] if cold else sto["rh"]
        note("storageHumidityPct", rh, "No sensor reading; used a typical value for this storage type.")
    capacity, got = _num(payload, "storageCapacityQtl", None, 0, 1_000_000, "Storage capacity")
    if not got:
        capacity = qty if storage_type != "none" else 0.0
        if storage_type != "none":
            note("storageCapacityQtl", capacity, "Not provided; assumed the lot fits.")
    store_cost, got = _num(payload, "storageCostPerQtlMonth", None, 0, 100_000, "Storage cost")
    if not got:
        store_cost = float(sto["cost"])
        if storage_type != "none":
            note("storageCostPerQtlMonth", store_cost, "Not provided; typical rate for this storage type.")

    distance, dist_given = _num(payload, "distanceKm", 0.0, 0, 5000, "Distance to better market")
    mode = str(payload.get("transportMode", "truck")).lower()
    if mode not in TRANSPORT:
        mode = "truck"
    dest_price, dest_given = _num(payload, "destinationPrice", None, 1, 1_000_000, "Distant-market price")
    fee, got = _num(payload, "mandiFeePct", 2.0, 0, 30, "Market fee %")
    if not got:
        note("mandiFeePct", fee, "Not provided; assumed 2% market fee / commission.")
    transit_hours, got = _num(payload, "transitHours", None, 0, 400, "Transit hours")
    if not got:
        transit_hours = distance / 35.0 + (4 if distance > 0 else 0)
        if distance > 0:
            note("transitHours", round(transit_hours, 1), "Not provided; estimated from distance at ~35 km/h plus loading time.")
    trip_cost, trip_given = _num(payload, "transportCostPerTrip", None, 0, 10_000_000, "Transport cost per trip")
    local_haul, _ = _num(payload, "localHaulCost", 5.0, 0, 10_000, "Local haul cost")

    f14, _ = _num(payload, "priceForecast14", None, 1, 1_000_000, "Price forecast (14 days)")
    f30, _ = _num(payload, "priceForecast30", None, 1, 1_000_000, "Price forecast (30 days)")
    msp, _ = _num(payload, "msp", None, 0, 1_000_000, "MSP / floor price")
    series = []
    raw_series = payload.get("priceSeries")
    if isinstance(raw_series, str):
        raw_series = [s for s in raw_series.replace("\n", ",").split(",") if s.strip()]
    if isinstance(raw_series, list):
        for item in raw_series[:365]:
            try:
                v = float(item)
            except (TypeError, ValueError):
                raise ValueError("Recent prices must be numbers separated by commas.")
            if v > 0:
                series.append(v)
    if not series and live["used"] and live.get("series"):
        series = live["series"]

    rain, got = _num(payload, "rainProbabilityPct", None, 0, 100, "Rain probability")
    if not got and _bool(payload, "useLiveSignals"):
        rain = _live_rain(payload, live)
        got = rain is not None
    if not got or rain is None:
        rain = 20.0
        note("rainProbabilityPct", rain, "No forecast supplied; assumed 20% chance of heavy rain this week.")
    cash_days, cash_given = _num(payload, "cashNeededWithinDays", None, 0, 3650, "Days until cash is needed")
    rate, got = _num(payload, "interestRatePct", 12.0, 0, 120, "Cost of capital %")
    if not got:
        note("interestRatePct", rate, "Not provided; assumed 12% a year opportunity / loan cost.")
    basis, _ = _num(payload, "costBasisPerQtl", 0.0, 0, 1_000_000, "Cost basis")

    proc_available = _bool(payload, "processingAvailable")
    proc_km, _ = _num(payload, "processingUnitKm", 10.0, 0, 5000, "Distance to processing unit")
    proc_cost, got = _num(payload, "processingCostPerQtl", None, 0, 1_000_000, "Processing cost")
    if proc_available and not got:
        proc_cost = float(profile["proc_cost"])
        note("processingCostPerQtl", proc_cost, "Not provided; typical cost for this process.")
    proc_mult, got = _num(payload, "processedPriceMultiplier", None, 0.1, 20, "Processed price multiplier")
    if proc_available and not got:
        proc_mult = profile["proc_mult"]
        note("processedPriceMultiplier", proc_mult, "Not provided; typical value uplift for this process.")

    # Which of the key signals did the user (or a live feed) actually provide?
    provided = {
        "price": price_given,
        "forecast": bool(f14 or f30 or len(series) >= 5),
        "condition": any(k in payload and str(payload[k]).strip() != "" for k in ("moisturePct", "damagePct", "daysSinceHarvest")),
        "storage": storage_type != "none" and any(k in payload and str(payload[k]).strip() != "" for k in ("storageTempC", "storageHumidityPct")),
        "logistics": dist_given and dest_given,
        "weather": "rainProbabilityPct" in payload and str(payload["rainProbabilityPct"]).strip() != "" or live.get("rain_live", False),
    }

    return {
        "persona": persona, "crop": crop, "profile": profile, "qty": qty, "price": price,
        "grade": grade, "moisture": moisture, "damage": damage, "days_since": days_since,
        "storage_type": storage_type, "storage": sto, "temp": temp, "rh": rh,
        "capacity": min(capacity, qty) if capacity else 0.0, "capacity_raw": capacity,
        "store_cost": store_cost,
        "distance": distance, "mode": mode, "dest_price": dest_price,
        "fee": fee / 100.0, "transit_hours": transit_hours, "trip_cost": trip_cost,
        "local_haul": local_haul, "f14": f14, "f30": f30, "msp": msp, "series": series,
        "rain": rain, "cash_days": cash_days, "rate": rate / 100.0, "basis": basis,
        "proc_available": proc_available, "proc_km": proc_km, "proc_cost": proc_cost, "proc_mult": proc_mult,
        "assumptions": assumptions, "provided": provided, "live": live,
        "lat": payload.get("lat"), "lon": payload.get("lon"),
    }


# ---------------------------------------------------------------------------
# Optional live signals (all fail soft; manual entry always works)
# ---------------------------------------------------------------------------

def _live_price(payload, live):
    endpoint = os.getenv("DRONACHARYA_MARKET_API_URL")
    if not endpoint:
        return None
    try:
        from climate_backend import http_json, normalize_market
        data = normalize_market(http_json(endpoint, {
            "crop": str(payload.get("crop", "")).lower(),
            "state": str(payload.get("state", "")).upper() or None,
            "market": payload.get("market"),
        }, timeout=8))
        if data.get("latest_price") is not None:
            live.update(used=True, series=data.get("series") or [])
            live["sources"].append("market price feed")
            return float(data["latest_price"])
    except Exception:  # noqa: BLE001 - never let a feed break the decision
        return None
    return None


def _live_rain(payload, live):
    try:
        lat, lon = float(payload.get("lat")), float(payload.get("lon"))
    except (TypeError, ValueError):
        return None
    try:
        from climate_backend import DEFAULT_WEATHER_URL, http_json
        data = http_json(os.getenv("DRONACHARYA_WEATHER_API_URL", DEFAULT_WEATHER_URL), {
            "latitude": lat, "longitude": lon, "forecast_days": 7, "timezone": "auto",
            "daily": "precipitation_probability_max",
        }, timeout=8)
        values = [v for v in (data.get("daily", {}).get("precipitation_probability_max") or []) if v is not None]
        if values:
            live.update(used=True, rain_live=True)
            live["sources"].append("weather forecast")
            return float(max(values))
    except Exception:  # noqa: BLE001
        return None
    return None


# ---------------------------------------------------------------------------
# Spoilage model
# ---------------------------------------------------------------------------

def _clamp(value, low, high):
    return max(low, min(high, value))


def loss_factors(ctx, storage_type=None, temp=None, rh=None):
    """Multipliers that scale the crop's base daily loss. Returns (rate_fraction, factors)."""
    p = ctx["profile"]
    st = storage_type or ctx["storage_type"]
    t = ctx["temp"] if temp is None else temp
    h = ctx["rh"] if rh is None else rh
    sto_factor = STORAGE[st]["loss"] if STORAGE[st]["loss"] is not None else 1.8
    if st == "cold_storage" and p["kind"] == "perishable":
        sto_factor = 0.3
    temp_f = _clamp(2 ** ((t - 25.0) / 10.0), 0.25, 4.0)

    if p["kind"] in ("grain", "fibre"):
        hum_f = 1 + max(0.0, h - 70.0) / 10.0 * 0.6
    elif p["kind"] == "tuber":
        hum_f = 1 + max(0.0, 80.0 - h) / 20.0 * 0.3 if p["cold_temp"] <= 4 and h < 80 else 1 + max(0.0, h - 90.0) / 10.0 * 0.4
        if ctx["crop"] == "onion":
            hum_f = 1 + max(0.0, h - 70.0) / 10.0 * 0.5
    else:
        hum_f = 1 + max(0.0, 85.0 - h) / 20.0 * 0.3
    hum_f = _clamp(hum_f, 0.8, 3.0)

    moist_f = 1.0
    if p["safe_moisture"] is not None and ctx["moisture"] is not None:
        moist_f = _clamp(1 + max(0.0, ctx["moisture"] - p["safe_moisture"]) * 0.35, 1.0, 4.0)
    dmg_f = 1 + ctx["damage"] / 10.0 * 0.5
    shelf_ref = max(1.0, 12.0 / max(p["base_loss"], 0.01))  # rough ambient shelf life in days
    age_f = 1 + min(ctx["days_since"] / shelf_ref, 1.0) * 0.5

    factors = {"storage": sto_factor, "temperature": temp_f, "humidity": hum_f,
               "moisture": moist_f, "damage": dmg_f, "age": age_f}
    rate = p["base_loss"] / 100.0 * sto_factor * temp_f * hum_f * moist_f * dmg_f * age_f
    return min(rate, 0.5), factors


def cum_loss(rate, days):
    return 1.0 - (1.0 - rate) ** max(days, 0.0)


def days_to_loss(rate, target=0.10):
    if rate <= 0:
        return 9999.0
    return math.log(1 - target) / math.log(1 - rate)


def quality_multiplier(grade, loss_fraction):
    """Price multiplier for grade and for quality slipping as spoilage builds."""
    return GRADE_FACTOR[grade] * (1.0 - min(0.30, loss_fraction * 0.6))


# ---------------------------------------------------------------------------
# Price outlook
# ---------------------------------------------------------------------------

def price_outlook(ctx):
    p = ctx["profile"]
    sigma_m = p["sigma_m"]
    drift_m = p["drift_m"]
    series = ctx["series"]
    source = "crop seasonal drift"
    if len(series) >= 5:
        returns = [(b - a) / a for a, b in zip(series, series[1:]) if a > 0]
        if len(returns) >= 4:
            mean = sum(returns) / len(returns)
            var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
            sigma_m = _clamp(math.sqrt(var) * math.sqrt(30), 0.01, 0.6)
        momentum_m = _clamp((series[-1] - series[0]) / series[0] / (len(series) - 1) * 30, -0.3, 0.3)
        drift_m = _clamp(drift_m + 0.35 * momentum_m, -0.15, 0.15)
        source = "recent price series blended with seasonal drift"
    points = [(0.0, ctx["price"])]
    if ctx["f14"]:
        points.append((14.0, ctx["f14"]))
    if ctx["f30"]:
        points.append((30.0, ctx["f30"]))
    if len(points) > 1:
        source = "your price forecast"
    points.sort()

    def price_at(day):
        # Known information (your forecast) is used as given; beyond it, only half of
        # the seasonal drift is assumed and total uplift is capped, so long holds are
        # never justified by extrapolation alone.
        last_day, last_price = points[-1]
        if len(points) == 1:
            last_day = 0.0
        if day <= last_day and len(points) > 1:
            for (d0, p0), (d1, p1) in zip(points, points[1:]):
                if day <= d1:
                    return p0 + (p1 - p0) * (day - d0) / (d1 - d0)
        factor = 1.0 if len(points) == 1 else 0.5
        grown = last_price * (1 + drift_m * factor * (day - last_day) / 30.0)
        return max(1.0, min(grown, ctx["price"] * 1.35))

    def downside_at(day):
        sigma = sigma_m * math.sqrt(max(day, 0.0) / 30.0)
        return price_at(day) * max(0.2, 1 - Z_P10 * sigma)

    return {"at": price_at, "down": downside_at, "sigma_m": sigma_m, "drift_m": drift_m, "source": source}


# ---------------------------------------------------------------------------
# Option evaluation
# ---------------------------------------------------------------------------

def _transport_cost(ctx, qty, distance, mode=None):
    spec = TRANSPORT[mode or ctx["mode"]]
    trips = max(1, math.ceil(qty / spec["capacity"]))
    per_trip = ctx["trip_cost"] if ctx["trip_cost"] is not None else distance * spec["rate"] * 1.5
    handling = qty * 10.0  # loading / unloading Rs per quintal
    return trips * per_trip + handling, trips


def _mk(action, qty_in, revenue, costs, loss_frac, price_used, **extra):
    """Assemble a standard option record. ``costs`` is a dict of Rs components."""
    net = revenue - sum(costs.values())
    return {"action": action, "revenue": revenue, "costs": costs, "net": net,
            "lossFraction": loss_frac, "priceUsed": price_used, **extra}


def eval_sell(ctx, outlook, qty=None):
    qty = ctx["qty"] if qty is None else qty
    p = ctx["profile"]
    handling = 0.015 if p["kind"] in ("perishable", "tuber") else 0.005
    after = qty * (1 - handling)
    price = outlook["at"](0)
    rev = after * price * quality_multiplier(ctx["grade"], handling)
    spoil_value = qty * price * handling
    costs = {"market fees": rev * ctx["fee"], "local haul": qty * ctx["local_haul"]}
    opt = _mk("SELL", qty, rev, costs, handling, price, qty=qty, days=0)
    opt["spoilageValue"] = spoil_value
    opt["downNet"] = after * outlook["down"](0) * quality_multiplier(ctx["grade"], handling) * (1 - ctx["fee"]) - costs["local haul"]
    return opt


def eval_transport(ctx, outlook, qty=None):
    if ctx["dest_price"] is None or ctx["distance"] <= 0:
        return None
    qty = ctx["qty"] if qty is None else qty
    p = ctx["profile"]
    spec = TRANSPORT[ctx["mode"]]
    rate, _ = loss_factors(ctx, storage_type="open_yard", temp=ctx["storage"]["temp"] if ctx["storage_type"] == "none" else ctx["temp"], rh=65)
    rate *= spec["loss"] / 1.8  # remove the open-yard factor, apply the vehicle's
    transit_days = ctx["transit_hours"] / 24.0
    loss = min(0.5, p["transit_handling"] + cum_loss(rate, transit_days))
    after = qty * (1 - loss)
    price = ctx["dest_price"] * (1 + outlook["drift_m"] * transit_days / 30.0)
    qm = quality_multiplier(ctx["grade"], loss)
    rev = after * price * qm
    haul, trips = _transport_cost(ctx, qty, ctx["distance"])
    costs = {"transport": haul, "market fees": rev * ctx["fee"]}
    opt = _mk("TRANSPORT", qty, rev, costs, loss, price, qty=qty, days=transit_days, trips=trips)
    opt["spoilageValue"] = qty * loss * price
    sigma = outlook["sigma_m"] * math.sqrt(max(transit_days, 0.5) / 30.0)
    opt["downNet"] = after * price * max(0.2, 1 - Z_P10 * sigma) * qm * (1 - ctx["fee"]) - haul
    return opt


def eval_hold(ctx, outlook, days, qty_stored, storage_type=None, temp=None, rh=None, storage_cost=None):
    """Hold ``qty_stored`` for ``days`` then sell (locally, or at the distant market if better)."""
    p = ctx["profile"]
    st = storage_type or ctx["storage_type"]
    rate, factors = loss_factors(ctx, storage_type=st, temp=temp, rh=rh)
    loss = cum_loss(rate, days)
    # one-off wetting loss when produce sits somewhere exposed during a rainy spell
    exposure = {"open_yard": 1.0, "farm_shed": 0.15}.get(st, 0.0)
    rain_loss = ctx["rain"] / 100.0 * 0.03 * exposure
    loss = min(0.6, loss + rain_loss + 0.005)  # + in/out handling
    after = qty_stored * (1 - loss)
    price_d = outlook["at"](days)
    qm = quality_multiplier(ctx["grade"], loss)

    route = "local"
    rev = after * price_d * qm
    exit_costs = {"market fees": rev * ctx["fee"], "local haul": qty_stored * ctx["local_haul"]}
    exit_cost = sum(exit_costs.values())
    transport_cost = 0.0
    if ctx["dest_price"] is not None and ctx["distance"] > 0:
        dest_d = ctx["dest_price"] * price_d / max(ctx["price"], 1.0)  # same trend at the far market
        haul, _ = _transport_cost(ctx, qty_stored, ctx["distance"])
        t_loss = p["transit_handling"] + cum_loss(rate * 0.5, ctx["transit_hours"] / 24.0)
        far_rev = qty_stored * (1 - loss) * (1 - t_loss) * dest_d * quality_multiplier(ctx["grade"], loss + t_loss)
        far_net = far_rev * (1 - ctx["fee"]) - haul
        if far_net > rev - exit_cost:
            route, rev = "market", far_rev
            exit_costs = {"market fees": far_rev * ctx["fee"]}
            transport_cost = haul

    months = days / 30.0
    storage_cost = ctx["store_cost"] if storage_cost is None else storage_cost
    start_value = qty_stored * ctx["price"]
    costs = dict(exit_costs)
    costs["storage"] = qty_stored * storage_cost * months + qty_stored * ctx["price"] * 0.003
    if transport_cost:
        costs["transport"] = transport_cost
    costs["cost of capital"] = start_value * _capital_rate(ctx, days) * days / 365.0

    opt = _mk("STORE", qty_stored, rev, costs, loss, price_d, qty=qty_stored, days=days, route=route)
    opt["spoilageValue"] = qty_stored * loss * price_d
    opt["dailyLossPct"] = rate * 100
    opt["factors"] = factors
    sigma = outlook["sigma_m"] * math.sqrt(days / 30.0)
    down_rev = rev * max(0.2, 1 - Z_P10 * sigma)
    opt["downNet"] = down_rev - sum(costs.values())
    return opt


def _capital_rate(ctx, days):
    """Urgent cash needs make holding expensive: bridge funding costs more than opportunity cost."""
    base = ctx["rate"]
    if ctx["cash_days"] is not None and days > ctx["cash_days"]:
        return max(base, 0.24)
    return base


def eval_process(ctx, outlook, qty=None):
    if not ctx["proc_available"] or ctx["proc_mult"] is None:
        return None
    qty = ctx["qty"] if qty is None else qty
    p = ctx["profile"]
    lag = p["proc_lag"]
    # raw material waits for the processing slot in the user's existing conditions
    rate, _ = loss_factors(ctx)
    loss = min(0.4, cum_loss(rate, lag) + p["transit_handling"])
    after = qty * (1 - loss)
    price = outlook["at"](lag) * ctx["proc_mult"]
    qm = quality_multiplier(ctx["grade"], loss * 0.5)  # processing hides some cosmetic quality loss
    rev = after * price * qm
    to_unit = qty * ctx["proc_km"] * TRANSPORT["truck"]["rate"] * 1.5 / TRANSPORT["truck"]["capacity"]
    costs = {"processing": qty * (ctx["proc_cost"] or 0.0), "transport to unit": to_unit,
             "market fees": rev * 0.01, "cost of capital": qty * ctx["price"] * _capital_rate(ctx, lag) * lag / 365.0}
    opt = _mk("PROCESS", qty, rev, costs, loss, price, qty=qty, days=lag)
    opt["spoilageValue"] = qty * loss * outlook["at"](lag)
    sigma = outlook["sigma_m"] * 0.7 * math.sqrt(max(lag, 1) / 30.0)  # processed goods swing less
    opt["downNet"] = rev * max(0.2, 1 - Z_P10 * sigma) - sum(costs.values())
    return opt


def best_hold(ctx, outlook, storage_type=None, temp=None, rh=None, storage_cost=None, capacity=None):
    """Search holding periods; return (best option or None, full curve)."""
    cap = ctx["capacity"] if capacity is None else capacity
    if cap <= 0:
        return None, []
    qty_stored = min(ctx["qty"], cap)
    curve, best, score_best = [], None, None
    lam = PERSONAS[ctx["persona"]]["risk_aversion"]
    for d in HOLD_DAYS:
        opt = eval_hold(ctx, outlook, d, qty_stored, storage_type, temp, rh, storage_cost)
        curve.append({"day": d, "net": round(opt["net"]), "downNet": round(opt["downNet"]),
                      "lossPct": round(opt["lossFraction"] * 100, 1), "price": round(opt["priceUsed"], 1)})
        if opt["lossFraction"] > 0.30:
            break  # past this point the lot is no longer worth holding
        score = opt["net"] - lam * (opt["net"] - opt["downNet"])
        if score_best is None or score > score_best:
            best, score_best = opt, score
    return best, curve


# ---------------------------------------------------------------------------
# Analysis orchestration
# ---------------------------------------------------------------------------

def _rs(value):
    return round(float(value), 0)


def analyze(payload):
    ctx = parse_inputs(payload)
    outlook = price_outlook(ctx)
    lam = PERSONAS[ctx["persona"]]["risk_aversion"]
    qty = ctx["qty"]

    sell = eval_sell(ctx, outlook)
    transport = eval_transport(ctx, outlook)
    hold, curve = best_hold(ctx, outlook)
    process = eval_process(ctx, outlook)

    # Partial storage: hold what fits, move the rest by the best immediate route.
    remainder_note = None
    if hold is not None and ctx["capacity"] < qty:
        rest = qty - ctx["capacity"]
        rest_sell = eval_sell(ctx, outlook, rest)
        rest_tr = eval_transport(ctx, outlook, rest)
        rest_opt = max([o for o in (rest_sell, rest_tr) if o], key=lambda o: o["net"])
        hold = _combine(hold, rest_opt)
        remainder_note = f"Storage fits {ctx['capacity']:.0f} of {qty:.0f} quintals; the other {rest:.0f} are sent by the best immediate route ({rest_opt['action'].lower()})."

    raw = {"SELL": sell, "TRANSPORT": transport, "STORE": hold, "PROCESS": process}
    options = []
    for action, opt in raw.items():
        options.append(_finalise_option(ctx, action, opt, lam))
    options.sort(key=lambda o: (not o["available"], -o["riskAdjusted"] if o["available"] else 0))

    best = next((o for o in options if o["available"]), None)
    if best is None:
        raise ValueError("No feasible option could be computed from these inputs.")
    second = next((o for o in options if o["available"] and o is not best), None)

    # What would a dry warehouse unlock if the user has no storage?
    unlock = None
    if ctx["storage_type"] == "none":
        w = STORAGE["warehouse"]
        opt, _ = best_hold(ctx, outlook, storage_type="warehouse", temp=w["temp"], rh=w["rh"],
                           storage_cost=w["cost"], capacity=qty)
        if opt is not None and opt["net"] > best["net"] + 1:
            unlock = {"extraValue": _rs(opt["net"] - best["net"]), "holdDays": opt["days"],
                      "maxRentPerQtlMonth": round(w["cost"] + (opt["net"] - best["net"]) / (qty * max(opt["days"] / 30.0, 0.1)), 1)}

    signals = build_signals(ctx, outlook, sell, transport, hold)
    breakeven = build_breakeven(ctx, outlook, best, sell, hold, transport)
    plan = build_plan(ctx, best, signals, breakeven, hold)
    alerts = [s for s in signals if s["status"] == "red"]
    margin = (best["net"] - second["net"]) / max(abs(best["net"]), 1.0) if second else 1.0
    confidence = build_confidence(ctx, margin)

    labels = ACTION_LABELS[ctx["persona"]]
    cost_basis_total = ctx["basis"] * qty
    result = {
        "persona": ctx["persona"], "personaLabel": PERSONAS[ctx["persona"]]["label"],
        "crop": ctx["crop"], "cropLabel": ctx["profile"]["label"], "quantityQtl": qty,
        "recommendation": {
            "action": best["action"], "label": labels[best["action"]],
            "headline": headline(ctx, best, sell, ctx["persona"], labels),
            "netValue": best["net"], "profit": _rs(best["net"] - cost_basis_total) if cost_basis_total else None,
            "vsSellNow": _rs(best["net"] - sell["net"]),
            "avoidedLoss": _rs(max(o["net"] for o in options if o["available"]) - min(o["net"] for o in options if o["available"])),
            "holdDays": best.get("holdDays"), "confidence": confidence,
            "marginOverNext": round(margin * 100, 1),
        },
        "options": options, "signals": signals, "alerts": alerts, "leakage": best["costBreakdown"],
        "holdCurve": curve, "breakeven": breakeven, "actionPlan": plan,
        "storageUnlock": unlock, "notes": [remainder_note] if remainder_note else [],
        "priceOutlook": {"source": outlook["source"], "monthlyDriftPct": round(outlook["drift_m"] * 100, 2),
                         "monthlyVolatilityPct": round(outlook["sigma_m"] * 100, 1),
                         "p14": round(outlook["at"](14), 1), "p30": round(outlook["at"](30), 1),
                         "p60": round(outlook["at"](60), 1)},
        "assumptions": ctx["assumptions"],
        "dataCompleteness": {"provided": ctx["provided"],
                             "score": round(100 * sum(ctx["provided"].values()) / len(ctx["provided"]))},
        "liveSources": ctx["live"]["sources"],
        "disclaimer": "Planning aid built on illustrative coefficients and the numbers you supplied. "
                      "It is not an official advisory; confirm prices with your mandi and storage conditions on site.",
        "createdAt": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    return result


def _combine(hold, rest):
    """Merge a partial-storage hold with the immediately-sold remainder."""
    costs = dict(hold["costs"])
    for key, value in rest["costs"].items():
        costs[key] = costs.get(key, 0.0) + value
    total_qty = hold["qty"] + rest["qty"]
    merged = _mk("STORE", total_qty, hold["revenue"] + rest["revenue"], costs,
                 (hold["lossFraction"] * hold["qty"] + rest["lossFraction"] * rest["qty"]) / total_qty,
                 hold["priceUsed"], qty=total_qty, days=hold["days"], route=hold.get("route"))
    merged["spoilageValue"] = hold["spoilageValue"] + rest["spoilageValue"]
    merged["downNet"] = hold["downNet"] + rest["downNet"]
    merged["dailyLossPct"] = hold.get("dailyLossPct")
    merged["factors"] = hold.get("factors")
    merged["partial"] = True
    return merged


def _finalise_option(ctx, action, opt, lam):
    labels = ACTION_LABELS[ctx["persona"]]
    if opt is None:
        reasons = {
            "TRANSPORT": "Enter the distant-market price and distance to evaluate this option.",
            "STORE": "No usable storage. See the storage opportunity below." if ctx["storage_type"] == "none" else "Storage capacity is zero.",
            "PROCESS": "Mark processing as available and enter its details to evaluate this option.",
        }
        return {"action": action, "label": labels[action], "available": False, "reason": reasons.get(action, "Not available."),
                "net": None, "riskAdjusted": None}
    net, down = opt["net"], opt["downNet"]
    spread = max(0.0, net - down)
    risk_adj = net - lam * spread
    qty = ctx["qty"]
    breakdown = [{"item": "Spoilage / handling loss", "amount": _rs(opt["spoilageValue"])}]
    for name, amount in opt["costs"].items():
        breakdown.append({"item": name[0].upper() + name[1:], "amount": _rs(amount)})
    breakdown = [b for b in breakdown if b["amount"] > 0]
    risk_score = _clamp(round(100 * (0.55 * (spread / max(opt["revenue"], 1.0)) * 3 + 0.45 * min(opt["lossFraction"] * 4, 1.0))), 0, 100)
    option = {
        "action": action, "label": labels[action], "available": True,
        "net": _rs(net), "netPerQtl": round(net / qty, 1), "downside": _rs(down), "riskAdjusted": _rs(risk_adj),
        "riskScore": int(risk_score), "spoilageLossPct": round(opt["lossFraction"] * 100, 1),
        "spoilageLossValue": _rs(opt["spoilageValue"]), "holdDays": round(opt["days"], 1) if opt["days"] else 0,
        "costBreakdown": breakdown, "revenue": _rs(opt["revenue"]),
        "detail": option_detail(ctx, action, opt),
    }
    return option


def option_detail(ctx, action, opt):
    if action == "SELL":
        return f"Sell at about Rs {opt['priceUsed']:.0f}/qtl in the local market today."
    if action == "TRANSPORT":
        return (f"{opt['trips']} {TRANSPORT[ctx['mode']]['label'].lower()} trip(s), {ctx['distance']:.0f} km, "
                f"about {ctx['transit_hours']:.0f} h in transit; sells near Rs {opt['priceUsed']:.0f}/qtl.")
    if action == "STORE":
        where = STORAGE[ctx["storage_type"]]["label"].lower()
        route = " and move it to the distant market" if opt.get("route") == "market" else ""
        part = " (partly)" if opt.get("partial") else ""
        return f"Hold{part} about {opt['days']:.0f} days in {where}, then sell{route} near Rs {opt['priceUsed']:.0f}/qtl."
    return f"{ctx['profile']['proc_name']}; ready in about {opt['days']:.0f} days, sells near Rs {opt['priceUsed']:.0f}/qtl of input."


def headline(ctx, best, sell, persona, labels):
    gain = best["net"] - sell["net"]
    label = labels[best["action"]]
    if best["action"] == "SELL":
        return f"{label}. Holding or moving this lot does not beat today's local sale once spoilage, costs and risk are counted."
    return (f"{label}: about Rs {gain:,.0f} more than selling locally now"
            + (f", with a holding window of about {best['holdDays']:.0f} days." if best["action"] == "STORE" else "."))


def build_confidence(ctx, margin):
    score = sum(ctx["provided"].values()) / len(ctx["provided"])
    if score >= 0.7 and margin >= 0.05:
        level = "High"
    elif score >= 0.4 and margin >= 0.02:
        level = "Medium"
    else:
        level = "Low"
    reasons = []
    if score < 0.7:
        reasons.append("some key signals were assumed rather than measured")
    if margin < 0.05:
        reasons.append("the top two options are close")
    return {"level": level, "reasons": reasons}


# ---------------------------------------------------------------------------
# Signals, break-evens and the action plan
# ---------------------------------------------------------------------------

def build_signals(ctx, outlook, sell, transport, hold):
    p = ctx["profile"]
    rate, factors = loss_factors(ctx)
    d10 = days_to_loss(rate)
    out = []

    # crop condition
    cond_status, cond_msg = "green", "Produce condition supports a normal holding period."
    if ctx["damage"] > 15 or ctx["grade"] == "C":
        cond_status, cond_msg = "red", "Damage or low grade is cutting price and speeding spoilage; sell or process soon."
    elif ctx["damage"] > 8 or factors["moisture"] > 1.5 or ctx["grade"] == "B" and factors["moisture"] > 1.2:
        cond_status, cond_msg = "amber", "Moisture or damage is above the safe level; dry/sort before holding."
    out.append({"key": "condition", "label": "Crop condition", "status": cond_status,
                "value": f"Grade {ctx['grade']}, {ctx['damage']:.0f}% damage" + (f", {ctx['moisture']:.0f}% moisture" if ctx["moisture"] is not None else ""),
                "message": cond_msg})

    # storage
    if ctx["storage_type"] == "none":
        out.append({"key": "storage", "label": "Storage", "status": "amber", "value": "None available",
                    "message": "No storage means the lot must move now; spoilage exposure rises each day."})
    else:
        sf = factors["storage"] * factors["temperature"] * factors["humidity"]
        status = "red" if sf > 2.5 else "amber" if sf > 1.2 else "green"
        msg = {"green": "Storage conditions are suitable for this crop.",
               "amber": "Storage is workable but warmer or more humid than ideal.",
               "red": "Storage conditions are speeding spoilage; hold only briefly."}[status]
        out.append({"key": "storage", "label": "Storage", "status": status,
                    "value": f"{STORAGE[ctx['storage_type']]['label']}, {ctx['temp']:.0f} C, {ctx['rh']:.0f}% RH", "message": msg})

    # spoilage
    safe = min(d10, 365)
    status = "red" if safe < 5 else "amber" if safe < 21 else "green"
    out.append({"key": "spoilage", "label": "Spoilage risk", "status": status,
                "value": f"~{rate * 100:.2f}%/day, 10% loss in ~{safe:.0f} days" if safe < 365 else f"~{rate * 100:.3f}%/day",
                "message": {"red": "Very short safe window. Act within days.", "amber": "Limited safe window; plan an exit date.",
                            "green": "Long safe window under current conditions."}[status]})

    # logistics
    if transport is not None:
        share = transport["costs"]["transport"] / max(transport["revenue"], 1.0)
        status = "red" if share > 0.25 or transport["lossFraction"] > 0.10 else "amber" if share > 0.10 or transport["lossFraction"] > 0.05 else "green"
        out.append({"key": "logistics", "label": "Logistics", "status": status,
                    "value": f"Transport {share * 100:.0f}% of sale value, {transport['lossFraction'] * 100:.1f}% transit loss",
                    "message": {"green": "Haulage is affordable relative to the price gap.", "amber": "Haulage takes a noticeable share of the gain.",
                                "red": "Haulage or transit loss eats most of the extra price."}[status]})
    else:
        out.append({"key": "logistics", "label": "Logistics", "status": "amber", "value": "No distant market entered",
                    "message": "Add a distant-market price and distance to test moving the lot."})

    # price
    status, msg = "green", f"Price outlook from {outlook['source']}."
    drift = outlook["drift_m"] * 100
    if ctx["msp"] and ctx["price"] < ctx["msp"]:
        status, msg = "red", f"Local price is below the floor price (Rs {ctx['msp']:.0f}); look for a procurement centre before selling."
    elif outlook["sigma_m"] > 0.15:
        status, msg = "amber", "Prices swing widely for this crop; avoid committing everything at once."
    out.append({"key": "price", "label": "Market price", "status": status,
                "value": f"Rs {ctx['price']:.0f}/qtl, trend {drift:+.1f}%/mo, volatility {outlook['sigma_m'] * 100:.0f}%/mo", "message": msg})

    # weather
    status = "red" if ctx["rain"] >= 60 else "amber" if ctx["rain"] >= 35 else "green"
    exposed = ctx["storage_type"] in ("none", "open_yard")
    msg = {"green": "Low rain risk this week.", "amber": "Moderate rain risk; cover produce.",
           "red": "High rain risk" + ("; unprotected produce will be damaged. Move or cover it." if exposed else "; keep produce dry and sheltered.")}[status]
    out.append({"key": "weather", "label": "Weather", "status": status, "value": f"{ctx['rain']:.0f}% chance of heavy rain", "message": msg})

    # cash
    if ctx["cash_days"] is not None:
        status = "red" if ctx["cash_days"] <= 7 else "amber" if ctx["cash_days"] <= 21 else "green"
        out.append({"key": "cash", "label": "Cash need", "status": status, "value": f"Cash needed within {ctx['cash_days']:.0f} days",
                    "message": "Holding beyond that date is costed at a higher funding rate." if status != "green" else "Cash timing leaves room to wait."})
    return out


def build_breakeven(ctx, outlook, best, sell, hold, transport):
    out = {}
    if hold is not None and hold["days"] > 0:
        qty_after = hold["qty"] * (1 - hold["lossFraction"])
        qm = quality_multiplier(ctx["grade"], hold["lossFraction"])
        other_costs = sum(v for k, v in hold["costs"].items() if k != "market fees")
        denom = qty_after * qm * (1 - ctx["fee"])
        if denom > 0 and hold["qty"] == ctx["qty"]:
            needed = (sell["net"] + other_costs) / denom
            out["holdPriceNeeded"] = {"price": round(needed, 1), "days": round(hold["days"]),
                                      "text": f"Holding for ~{hold['days']:.0f} days only pays off if the price reaches about Rs {needed:.0f}/qtl (today Rs {ctx['price']:.0f})."}
    if transport is not None and ctx["dest_price"]:
        spec = TRANSPORT[ctx["mode"]]
        per_qtl_km = spec["rate"] * 1.5 / min(spec["capacity"], ctx["qty"]) if ctx["trip_cost"] is None else ctx["trip_cost"] / max(ctx["distance"], 1) / min(spec["capacity"], ctx["qty"])
        gain_per_qtl = (transport["revenue"] * (1 - ctx["fee"]) - sell["net"]) / ctx["qty"] - 10.0  # before haulage, less handling
        if per_qtl_km > 0 and gain_per_qtl > 0:
            km = min(gain_per_qtl / per_qtl_km, 3000)
            out["maxDistanceKm"] = {"km": round(km), "text": f"Moving the lot stays worthwhile up to roughly {km:.0f} km at this price gap."}
    out["sellTrigger"] = {"price": round(ctx["price"] * 0.95, 1),
                          "text": f"Re-run this analysis if the local price falls below Rs {ctx['price'] * 0.95:.0f}/qtl or rises above Rs {ctx['price'] * 1.08:.0f}/qtl."}
    return out


def build_plan(ctx, best, signals, breakeven, hold):
    steps = []
    action = best["action"]
    p = ctx["profile"]
    red = [s for s in signals if s["status"] == "red"]
    if action == "SELL":
        steps += ["Sell within the next 24-48 hours while quality is highest.",
                  f"Do not accept less than about Rs {ctx['price'] * 0.97:.0f}/qtl; compare two or three buyers.",
                  "Grade and sort first; better grade moves the price directly."]
    elif action == "TRANSPORT":
        steps += [f"Book a {TRANSPORT[ctx['mode']]['label'].lower()} and confirm the distant-market price before loading.",
                  "Load early so the lot arrives in the morning trading window.",
                  "Pack to limit transit damage and keep the vehicle ventilated or cooled."]
    elif action == "STORE":
        steps += [f"Move the lot into {STORAGE[ctx['storage_type']]['label'].lower()} and keep a log of temperature and humidity.",
                  f"Plan to sell in about {best['holdDays']:.0f} days or earlier if the price target is reached."]
        if ctx["moisture"] is not None and p["safe_moisture"] is not None and ctx["moisture"] > p["safe_moisture"]:
            steps.insert(0, f"Dry the produce to at most {p['safe_moisture']}% moisture before storing; it is at {ctx['moisture']:.0f}%.")
        if "holdPriceNeeded" in breakeven:
            steps.append(breakeven["holdPriceNeeded"]["text"])
    else:
        steps += [f"Arrange {p['proc_name'].lower()} and book the slot before the lot ages further.",
                  "Agree the processed-product price in advance with the buyer."]
    if any(s["key"] == "weather" for s in red):
        steps.insert(0, "Cover or move produce today because heavy rain is likely.")
    if any(s["key"] == "cash" for s in red) and action == "STORE":
        steps.append("Cash is needed soon: consider selling part of the lot now.")
    steps.append(breakeven["sellTrigger"]["text"])
    return steps


# ---------------------------------------------------------------------------
# Portfolio (aggregators, warehouses, supply-chain operators)
# ---------------------------------------------------------------------------

def analyze_portfolio(payload):
    lots = payload.get("lots")
    if not isinstance(lots, list) or not lots:
        raise ValueError("Add at least one lot.")
    if len(lots) > 200:
        raise ValueError("A portfolio run supports up to 200 lots.")
    shared = {k: v for k, v in payload.items() if k != "lots"}
    rows, errors = [], []
    for index, lot in enumerate(lots, start=1):
        merged = {**shared, **{k: v for k, v in (lot or {}).items() if v not in (None, "")}}
        try:
            result = analyze(merged)
        except ValueError as exc:
            errors.append({"lot": lot.get("name") or f"Lot {index}", "error": str(exc)})
            continue
        rec = result["recommendation"]
        sig = {s["key"]: s["status"] for s in result["signals"]}
        spoil = next(s for s in result["signals"] if s["key"] == "spoilage")
        reds = len(result["alerts"])
        urgency = 100 if sig.get("spoilage") == "red" else 60 if sig.get("spoilage") == "amber" else 20
        urgency += 10 * reds
        best = next(o for o in result["options"] if o["available"])
        rows.append({
            "lot": (lot or {}).get("name") or f"Lot {index}", "crop": result["cropLabel"], "quantityQtl": result["quantityQtl"],
            "action": rec["action"], "label": rec["label"], "netValue": rec["netValue"], "vsSellNow": rec["vsSellNow"],
            "holdDays": rec["holdDays"], "spoilage": spoil["value"], "spoilageStatus": sig.get("spoilage"),
            "valueAtRisk": best["spoilageLossValue"], "urgency": urgency, "redSignals": [s["label"] for s in result["alerts"]],
            "confidence": rec["confidence"]["level"],
        })
    rows.sort(key=lambda r: (-r["urgency"], -r["valueAtRisk"]))
    totals = {
        "lots": len(rows), "quantityQtl": round(sum(r["quantityQtl"] for r in rows), 1),
        "expectedNet": _rs(sum(r["netValue"] for r in rows)), "gainVsSellAll": _rs(sum(r["vsSellNow"] for r in rows)),
        "valueAtRisk": _rs(sum(r["valueAtRisk"] for r in rows)),
        "byAction": {a: sum(1 for r in rows if r["action"] == a) for a in ("SELL", "TRANSPORT", "STORE", "PROCESS")},
    }
    return {"queue": rows, "totals": totals, "errors": errors}


# ---------------------------------------------------------------------------
# Persistence + routes
# ---------------------------------------------------------------------------

DECISION_SCHEMA = """
CREATE TABLE IF NOT EXISTS decision_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    persona TEXT NOT NULL,
    crop TEXT NOT NULL,
    quantity_qtl REAL NOT NULL,
    recommended_action TEXT NOT NULL,
    net_value REAL,
    input_json TEXT NOT NULL,
    result_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decision_runs_user ON decision_runs(user_id, created_at DESC);
"""


def init_decision_db():
    with get_connection() as connection:
        connection.executescript(DECISION_SCHEMA)
        connection.commit()


def _user_id():
    return session.get("user_id")


def _unauthorised():
    return jsonify({"error": "Please log in before using this feature."}), 401


@decision_bp.get("/harvest-decision", endpoint="harvest_decision")
def harvest_decision_page():
    if _user_id() is None:
        return redirect(url_for("login"))
    return render_template("harvest_decision.html")


@decision_bp.get("/api/decision/reference")
def decision_reference():
    return jsonify({
        "crops": {k: {"label": v["label"], "kind": v["kind"], "safeMoisture": v["safe_moisture"], "processing": v["proc_name"]} for k, v in CROPS.items()},
        "storage": {k: {"label": v["label"]} for k, v in STORAGE.items()},
        "transport": {k: {"label": v["label"], "capacityQtl": v["capacity"]} for k, v in TRANSPORT.items()},
        "personas": {k: v["label"] for k, v in PERSONAS.items()},
        "unit": "Prices in Rs per quintal; quantities in quintals (1 quintal = 100 kg).",
    })


@decision_bp.post("/api/decision/analyze")
def decision_analyze():
    user_id = _user_id()
    if user_id is None:
        return _unauthorised()
    payload = request.get_json(silent=True) or {}
    try:
        result = analyze(payload)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except Exception:  # noqa: BLE001
        current_app_logger().exception("Decision analysis failed")
        return jsonify({"error": "Decision analysis failed. Please check the inputs and try again."}), 500

    with get_connection() as connection:
        cursor = connection.execute(
            "INSERT INTO decision_runs (user_id, persona, crop, quantity_qtl, recommended_action, net_value, input_json, result_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user_id, result["persona"], result["crop"], result["quantityQtl"], result["recommendation"]["action"],
             result["recommendation"]["netValue"], json.dumps(payload), json.dumps(result)),
        )
        connection.commit()
        result["id"] = cursor.lastrowid
    geniffy_memory.remember(user_id, geniffy_memory.note_decision(result), kind="decision")
    return jsonify(result)


@decision_bp.post("/api/decision/portfolio")
def decision_portfolio():
    if _user_id() is None:
        return _unauthorised()
    try:
        return jsonify(analyze_portfolio(request.get_json(silent=True) or {}))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@decision_bp.get("/api/decision/history")
def decision_history():
    user_id = _user_id()
    if user_id is None:
        return _unauthorised()
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, created_at, persona, crop, quantity_qtl, recommended_action, net_value FROM decision_runs "
            "WHERE user_id = ? ORDER BY id DESC LIMIT 30", (user_id,)).fetchall()
    return jsonify([dict(r) for r in rows])


@decision_bp.get("/api/decision/history/<int:run_id>")
def decision_history_detail(run_id):
    user_id = _user_id()
    if user_id is None:
        return _unauthorised()
    with get_connection() as connection:
        row = connection.execute("SELECT result_json, input_json FROM decision_runs WHERE id = ? AND user_id = ?",
                                 (run_id, user_id)).fetchone()
    if row is None:
        return jsonify({"error": "Saved decision not found."}), 404
    result = json.loads(row["result_json"])
    result["id"] = run_id
    result["input"] = json.loads(row["input_json"])
    return jsonify(result)


def current_app_logger():
    from flask import current_app
    return current_app.logger
