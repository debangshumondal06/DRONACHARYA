# DRONACHARYA

**Harvest-to-market decision intelligence for farmers and the agricultural supply chain.**

DRONACHARYA is a Flask-based agricultural intelligence prototype. Its purpose is to stop a good crop from becoming a bad outcome after harvest, by putting every signal that affects the money in one place and turning it into a clear **sell / store / transport / process** decision.

> **Demo data only:** the current sign-in is a prototype account lookup, not verified authentication. Use synthetic test values only—never enter real Aadhaar, phone, email, financial, or farm records. This package is suitable for evaluation and local demonstrations, not public production deployment.

## The problem this project solves

| | |
|---|---|
| **Precise problem** | Farmers can grow a crop successfully and still lose money through spoilage, storage, transport, timing, or market volatility. |
| **Root cause** | Crop condition, storage, logistics, price, and spoilage signals are disconnected from the sell / store / transport / process decision. |
| **Primary users** | Farmers, aggregators, warehouses, and agricultural supply-chain operators. |

## How the project answers it

The **Harvest Decision** module (`decision_backend.py`, `/harvest-decision`) joins the five signal families and evaluates the four actions on one basis, net rupees after every loss and cost:

| Signal | Where it comes from | What it drives |
|---|---|---|
| Crop condition | Grade, moisture, visible damage, days since harvest (from Field Visit) and quantity (from Estimate Yield) | Daily spoilage rate, price discount |
| Storage | Storage type, temperature, humidity, capacity, rent | Spoilage multiplier, safe holding window, hold cost |
| Spoilage | Computed from the above | Loss in quintals and rupees, days until 10% loss |
| Logistics | Distance, vehicle, trips, transit time, fees | Transport cost and transit loss |
| Price | Today's price, your 14/30-day view, recent price series, MSP, or the optional live market feed | Expected price by day, volatility, downside case |
| Weather and cash | Rain probability (manual or live Open-Meteo), cash deadline, cost of capital | Exposure losses, penalty for holding past a cash deadline |

The four actions:

- **Sell** at the local market now.
- **Transport** to a better, distant market.
- **Store** and sell later. The engine searches holding periods (3 to 180 days) and respects storage capacity, splitting the lot when space is short.
- **Process** for value-add (milling, pulping, dehydration and similar).

Each option is ranked by risk-adjusted value. The risk weight depends on the user's role (farmer, aggregator, warehouse operator, supply-chain operator) so the same facts can lead to different advice for different people.

Every result also shows: seven colour-coded signals, the money-leak breakdown (spoilage, storage, transport, fees, capital), a hold-period chart, break-even prices and distances that would change the answer, a step-by-step action plan, confidence with the reasons, and a full list of assumptions where a default stood in for missing data. If a farmer has no storage, it reports what access to a warehouse would be worth and the highest rent that still pays.

For aggregators, warehouses and operators, the **Many lots** tab ranks up to 200 lots into an action queue ordered by urgency and value at risk.

## Honest limits

Spoilage, storage, logistics and processing coefficients are illustrative planning defaults, not official figures, and results are only as good as the inputs. Replace the tables at the top of `decision_backend.py` with state-level data or sensor feeds as they become available. It is not an official advisory system, identity-verification service, financial marketplace, or production-ready machine-learning platform.

# Features

Harvest Decision (the core)
Compares sell, store, transport and process for one lot or many lots. Saved per user.
Implemented: `POST /api/decision/analyze`, `POST /api/decision/portfolio`, history endpoints.

Prototype login
Creates or retrieves a local development user using Aadhaar and phone-number fields.
Implemented for local demonstration; not official authentication.

CSV upload
Accepts a CSV file, detects numeric columns, reports missing values, and calculates a quality score.
Implemented.

Dataset prediction
Produces a transparent trend-baseline prediction and basic correlation factors.
Implemented as a demonstration model.

Analysis dashboard
Loads a saved analysis using its database ID.
Implemented.

Yield estimator
Computes an illustrative crop-yield estimate using crop, soil, irrigation, pH, area, and optional weather data. Its total yield can pre-fill the Harvest Decision quantity.
Implemented through the Flask API.

Yield history
Stores and retrieves the current visitor's or signed-in user's yield reports.
Implemented.

Field visits
Submits a field-visit request and stores its request code and payload in SQLite.
Implemented.

Climate and market
Weather, mandi price and news adapters, now registered in the app at `/climate-market`. Set `DRONACHARYA_MARKET_API_URL` to feed live prices into Harvest Decision.
Implemented; live market data needs a configured provider.

Store interface and marketplace API
Product listings and orders.
Implemented.

Assistant page
Prototype assistant interface with per-farmer Geniffy memory.
Page present; responses are prototype-level.


# Technology stack used

The prototype uses Flask for server-side routing, Jinja templates for page rendering, vanilla JavaScript for browser interactions, SQLite for local persistence, and the Python requests package for selected external data requests.


Python 3.10+ and Flask 3.x

HTML, CSS, Jinja templates, and vanilla JavaScript

SQLite 3

External weather data:
Open-Meteo geocoding, forecast, and archive endpoints
Browser speech:
Web Speech API / SpeechSynthesisUtterance

Dependencies:
Flask and requests





# Architecture

The application uses a single Flask process and a local SQLite database. Jinja renders HTML templates on the server. Browser-side JavaScript submits forms and JSON requests to Flask endpoints. Flask validates the request, runs the relevant application logic, and returns either an HTML page or a JSON response.



Browser
  │
  ├── Jinja-rendered pages in templates/
  ├── CSS in static/css/
  └── JavaScript controllers in static/js/
          │
          ▼
Flask application: app.py
  │
  ├── Authentication and sessions
  ├── CSV upload and analysis
  ├── Analysis dashboard
  ├── Field-visit API
  ├── Yield blueprint: yield_backend.py
  ├── Harvest Decision blueprint: decision_backend.py
  ├── Climate and market blueprint: climate_backend.py
  └── Marketplace blueprint: marketplace_backend.py
          │
          ▼
SQLite database: database/dronacharya.db



The yield blueprint can also request public geocoding and rainfall data from Open-Meteo. If those requests fail, the estimator falls back to a local calculation without live rainfall data.


# Repository structure:


DRONACHARYA-main/
├── app.py                         # Main Flask application and page/API routes
├── database.py                    # Shared SQLite connection, users, and analyses
├── data_cleaner.py                # CSV validation and quality analysis
├── predictor.py                   # Transparent trend-baseline prediction
├── recommender.py                 # Prototype recommendation cards
├── yield_backend.py               # Yield blueprint, calculation engine, history, CSV export
├── geniffy_memory.py              # Geniffy memory integration (per-farmer memory space)
├── decision_backend.py            # Harvest Decision engine + blueprint (sell/store/transport/process)
├── marketplace_backend.py         # Product and order marketplace blueprint
├── climate_backend.py             # Optional climate, market, news, and watchlist blueprint
├── api.js                         # Shared API helper kept in the project root
├── database/
│   ├── sqlite_schema.sql          # Main SQLite schema
│   └── postgres_schema.sql        # Reference PostgreSQL schema
├── templates/
│   ├── index.html                 # Protected home/dashboard landing page
│   ├── login.html                 # Prototype login form
│   ├── dashboard.html             # Uploaded dataset analysis result
│   ├── estimate_yield.html        # Connected yield estimator
│   ├── harvest_decision.html      # Harvest Decision page (one lot, many lots, history)
│   ├── yield.html                 # Legacy yield page retained for compatibility
│   ├── field_visit.html            # Field-visit request form
│   ├── store.html                 # Marketplace interface
│   ├── climate.html               # Climate/market/news interface
│   └── assistant.html             # Voice-enabled field assistant
├── static/
│   ├── css/style.css              # Shared stylesheet
│   ├── css/decision.css           # Harvest Decision styles
│   └── js/
│       ├── app.js                 # CSV upload controller
│       ├── decision.js            # Harvest Decision controller
│       ├── login.js               # Login controller
│       └── store.js               # Marketplace controller
├── uploads/.gitkeep               # Runtime upload directory placeholder
├── requirements.txt               # Python dependencies
├── test_integration.py            # Main end-to-end smoke test
├── test_decision_backend.py       # Harvest Decision engine and API tests (pytest)
└── test_climate_backend.py        # Climate blueprint tests


# Geniffy integration

Each signed-in farmer gets a private Geniffy memory space. Dataset analyses, yield estimates, field-visit requests and marketplace orders are saved to it as short, non-identifying notes (no Aadhaar, phone number or email is sent). The field assistant answers personal questions such as "which crop did I last estimate?" from that memory through `POST /api/assistant/memory`.

Setup: create an API key in the Geniffy app (API keys), then set `GENIFFY_API_KEY` before starting the app. Without the key the application runs exactly as before. `GET /api/health` reports whether Geniffy is enabled.


# Harvest Decision API

All routes except `reference` need a signed-in session. Prices are in rupees per quintal; quantities are in quintals.

| Route | Purpose |
|---|---|
| `GET /harvest-decision` | The page |
| `GET /api/decision/reference` | Crops, storage types, vehicles and roles |
| `POST /api/decision/analyze` | One lot: ranked options, signals, leakage, break-evens, plan |
| `POST /api/decision/portfolio` | Many lots: prioritised action queue and totals |
| `GET /api/decision/history` / `GET /api/decision/history/<id>` | Saved decisions for the signed-in user |

Minimum request: `{"crop": "wheat", "quantityQtl": 120, "currentPrice": 2300}`. Every other field is optional; missing values are replaced by disclosed defaults. Set `"useLiveSignals": true` (with `lat`/`lon`, and `DRONACHARYA_MARKET_API_URL` for prices) to pull live weather and price where configured; failures fall back to manual values silently.

# Running and testing

    pip install -r requirements.txt
    export DRONACHARYA_SECRET_KEY="a-long-random-string"
    python app.py

    python test_integration.py
    python -m pytest test_decision_backend.py test_climate_backend.py

Copy `.env.example` to `.env` to set the optional Geniffy key. Never commit `.env`.

Shared workspace navigation provides sign-out and a direct CSV-analysis route. Public marketplace responses do not expose seller contact details, and configured news-feed content is rendered as text with only HTTP(S) source links enabled.

## Product and interface direction

The prototype is organized around the post-harvest decision gap: comparing **sell now, store, transport, or process** for the same lot and estimating expected net value after storage, logistics, fees, timing and spoilage. Climate/market, crop-condition visits, yield estimates, the assistant and marketplace are supporting workflows rather than the core product promise.

All primary pages share the same dark forest-green palette, navigation hierarchy, typography and accessible focus treatment (`static/css/brand-system.css`, `templates/_nav.html`). The landing page explains the decision problem and routes users directly into the Harvest Decision workspace. Prototype and illustrative-data limitations remain disclosed in the interface.
