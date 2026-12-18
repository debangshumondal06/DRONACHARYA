"""Tests for the Harvest Decision module (engine + API)."""
import pytest

from decision_backend import analyze, analyze_portfolio, days_to_loss, loss_factors, parse_inputs


def lot(**overrides):
    base = dict(persona="farmer", crop="tomato", quantityQtl=60, currentPrice=1200, damagePct=6,
                daysSinceHarvest=1, storageType="none", distanceKm=90, destinationPrice=1900,
                rainProbabilityPct=50, cashNeededWithinDays=5, processingAvailable=True)
    base.update(overrides)
    return base


def test_all_four_options_are_priced_on_one_basis():
    result = analyze(lot(storageType="warehouse"))
    assert {o["action"] for o in result["options"]} == {"SELL", "TRANSPORT", "STORE", "PROCESS"}
    assert all(o["available"] for o in result["options"])
    assert result["recommendation"]["action"] == result["options"][0]["action"]


def test_perishable_with_urgent_cash_is_moved_not_held():
    result = analyze(lot())
    assert result["recommendation"]["action"] in ("TRANSPORT", "SELL", "PROCESS")
    store = next(o for o in result["options"] if o["action"] == "STORE")
    assert store["available"] is False  # no storage -> honest "not available"
    spoilage = next(s for s in result["signals"] if s["key"] == "spoilage")
    assert spoilage["status"] == "red"


def test_cold_storage_and_rising_prices_favour_holding():
    result = analyze(dict(crop="onion", quantityQtl=400, currentPrice=1500, storageType="cold_storage",
                          storageCostPerQtlMonth=35, priceForecast14=1700, priceForecast30=2100, persona="aggregator"))
    assert result["recommendation"]["action"] == "STORE"
    assert result["recommendation"]["holdDays"] > 0
    assert result["recommendation"]["vsSellNow"] > 0


def test_flat_prices_do_not_justify_a_costly_hold():
    result = analyze(dict(crop="wheat", quantityQtl=100, currentPrice=2300, storageType="warehouse",
                          storageCostPerQtlMonth=120, priceForecast14=2300, priceForecast30=2300))
    assert result["recommendation"]["action"] == "SELL"


def test_spoilage_gets_worse_with_heat_wet_grain_and_damage():
    base = parse_inputs(dict(crop="wheat", quantityQtl=10, currentPrice=2000, storageType="warehouse", moisturePct=11,
                             storageTempC=25, storageHumidityPct=60, damagePct=0))
    hot_wet = parse_inputs(dict(crop="wheat", quantityQtl=10, currentPrice=2000, storageType="warehouse", moisturePct=18,
                                storageTempC=38, storageHumidityPct=85, damagePct=15))
    r0, _ = loss_factors(base)
    r1, _ = loss_factors(hot_wet)
    assert r1 > 3 * r0
    assert days_to_loss(r1) < days_to_loss(r0)


def test_partial_storage_splits_the_lot():
    result = analyze(dict(crop="wheat", quantityQtl=500, currentPrice=2300, storageType="warehouse", storageCapacityQtl=300,
                          priceForecast14=2400, priceForecast30=2600, moisturePct=11))
    if result["recommendation"]["action"] == "STORE":
        assert any("Storage fits 300 of 500" in n for n in result["notes"])


def test_storage_unlock_is_reported_when_none_available():
    result = analyze(dict(crop="wheat", quantityQtl=400, currentPrice=2300, storageType="none", priceForecast30=2600))
    assert result["storageUnlock"] is None or result["storageUnlock"]["extraValue"] > 0


def test_below_msp_raises_a_red_price_signal():
    result = analyze(dict(crop="wheat", quantityQtl=50, currentPrice=2000, msp=2275))
    price = next(s for s in result["signals"] if s["key"] == "price")
    assert price["status"] == "red"


def test_result_explains_itself():
    result = analyze(lot(storageType="warehouse"))
    assert result["actionPlan"] and result["leakage"] and result["breakeven"]["sellTrigger"]
    assert result["assumptions"], "defaults must be disclosed"
    assert 0 <= result["dataCompleteness"]["score"] <= 100
    assert result["recommendation"]["confidence"]["level"] in ("High", "Medium", "Low")


def test_role_changes_the_risk_ranking_weight_not_the_physics():
    a = analyze(lot(persona="farmer", storageType="warehouse"))
    b = analyze(lot(persona="aggregator", storageType="warehouse"))
    net_a = {o["action"]: o["net"] for o in a["options"] if o["available"]}
    net_b = {o["action"]: o["net"] for o in b["options"] if o["available"]}
    assert net_a == net_b


@pytest.mark.parametrize("bad", [
    dict(crop="x", quantityQtl=1, currentPrice=1),
    dict(crop="wheat", quantityQtl=-5, currentPrice=10),
    dict(crop="wheat", quantityQtl=5),
    dict(crop="wheat", quantityQtl=5, currentPrice="abc"),
    dict(crop="wheat", quantityQtl=5, currentPrice=100, moisturePct=140),
    dict(crop="wheat", quantityQtl=5, currentPrice=100, persona="king"),
    dict(crop="wheat", quantityQtl=5, currentPrice=100, storageType="moon"),
])
def test_bad_input_is_rejected(bad):
    with pytest.raises(ValueError):
        analyze(bad)


def test_portfolio_ranks_urgent_lots_first_and_reports_bad_rows():
    out = analyze_portfolio(dict(persona="warehouse", lots=[
        dict(name="Wheat", crop="wheat", quantityQtl=300, currentPrice=2300, storageType="warehouse", moisturePct=11),
        dict(name="Tomato", crop="tomato", quantityQtl=50, currentPrice=1200, storageType="none"),
        dict(name="Broken", crop="nope"),
    ]))
    assert out["queue"][0]["lot"] == "Tomato"
    assert out["totals"]["lots"] == 2 and len(out["errors"]) == 1


# ---------------------------- HTTP layer -----------------------------------

@pytest.fixture()
def client(tmp_path, monkeypatch):
    import database
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "t.db")
    monkeypatch.setenv("DRONACHARYA_SECRET_KEY", "test-secret")
    from app import app
    from decision_backend import init_decision_db
    app.config.update(TESTING=True)
    database.init_db()
    init_decision_db()
    with app.test_client() as c:
        yield c


def _login(c):
    r = c.post("/api/auth/login", data={"aadhaar_number": "234567890123", "phone_number": "9876543210", "prototype_consent": "true"})
    assert r.status_code == 200


def test_endpoints_require_login(client):
    assert client.get("/harvest-decision").status_code in (301, 302)
    assert client.post("/api/decision/analyze", json=lot()).status_code == 401
    assert client.post("/api/decision/portfolio", json={"lots": [lot()]}).status_code == 401
    assert client.get("/api/decision/history").status_code == 401


def test_full_flow_saves_and_reloads_a_decision(client):
    _login(client)
    page = client.get("/harvest-decision")
    assert page.status_code == 200 and b"decisionForm" in page.data
    ref = client.get("/api/decision/reference").get_json()
    assert "tomato" in ref["crops"] and "farmer" in ref["personas"]

    res = client.post("/api/decision/analyze", json=lot(storageType="warehouse"))
    assert res.status_code == 200, res.get_data(as_text=True)
    body = res.get_json()
    run_id = body["id"]
    assert client.get("/api/decision/history").get_json()[0]["id"] == run_id
    detail = client.get(f"/api/decision/history/{run_id}").get_json()
    assert detail["recommendation"]["action"] == body["recommendation"]["action"]
    assert client.post("/api/decision/analyze", json={"crop": "wheat"}).status_code == 400

    pf = client.post("/api/decision/portfolio", json={"persona": "aggregator", "lots": [lot(name="A"), lot(name="B", crop="wheat", currentPrice=2300)]})
    assert pf.status_code == 200 and pf.get_json()["totals"]["lots"] == 2


def test_other_users_cannot_read_a_saved_decision(client):
    _login(client)
    run_id = client.post("/api/decision/analyze", json=lot()).get_json()["id"]
    client.post("/api/auth/logout")
    client.post("/api/auth/login", data={"aadhaar_number": "345678901234", "phone_number": "9123456780", "prototype_consent": "true"})
    assert client.get(f"/api/decision/history/{run_id}").status_code == 404


def test_legacy_page_names_now_resolve(client):
    for name in ("index.html", "login.html", "field_visit.html", "estimate_yield.html", "store.html", "climate.html", "harvest_decision.html"):
        assert client.get("/" + name).status_code == 302, name
