"""Geniffy memory integration for DRONACHARYA.

Gives every signed-in farmer a private Geniffy memory space ("farmer_<id>").
Farm activity (dataset analyses, yield estimates, field visits, marketplace
orders) is written to that space, and the field assistant reads it back to
answer personal questions such as "which crop did I last estimate?".

Setup:
    pip install -r requirements.txt
    export GENIFFY_API_KEY=...   # create one in the Geniffy app under API keys

The integration is fail-soft: with no key set, or if Geniffy cannot be reached,
every function returns quietly and the rest of the application works as before.
No Aadhaar, phone number or email is ever sent to Geniffy.
"""

import logging
import os
import threading
from pathlib import Path

logger = logging.getLogger(__name__)


def _load_local_env():
    """Read GENIFFY_API_KEY from a local .env file if it is not already set."""
    if os.getenv("GENIFFY_API_KEY"):
        return
    env_path = Path(__file__).resolve().parent / ".env"
    try:
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("GENIFFY_API_KEY="):
                value = line.split("=", 1)[1].strip().strip("\"'")
                if value:
                    os.environ["GENIFFY_API_KEY"] = value
                return
    except OSError:
        pass


_load_local_env()

_client = None
_client_lock = threading.Lock()


def is_enabled():
    return bool(os.getenv("GENIFFY_API_KEY"))


def _get_client():
    global _client
    if not is_enabled():
        return None
    with _client_lock:
        if _client is None:
            try:
                from geniffy import Geniffy

                _client = Geniffy(
                    timeout=8.0,
                    max_retries=1,
                    integration="dronacharya/1.0.0",
                )
            except Exception:
                logger.exception("Geniffy client could not be created")
                return None
    return _client


def _space(user_id):
    client = _get_client()
    if client is None or user_id is None:
        return None
    return client.space(f"farmer_{user_id}")


def _remember_now(user_id, text, kind):
    try:
        space = _space(user_id)
        if space is None:
            return
        space.memories.add(text, labels={"app": "dronacharya", "kind": kind})
    except Exception:
        logger.warning("Geniffy could not save a %s note", kind, exc_info=True)


def remember(user_id, text, kind="activity"):
    """Save one note to the farmer's memory without slowing the request."""
    if not is_enabled() or user_id is None or not text:
        return
    threading.Thread(
        target=_remember_now,
        args=(user_id, text, kind),
        daemon=True,
    ).start()


def ask(user_id, question):
    """Answer from the farmer's own memory. Returns text, or None if unknown."""
    try:
        space = _space(user_id)
        if space is None or not str(question or "").strip():
            return None
        result = space.ask(str(question).strip()[:500])
        answer = getattr(result, "answer", None)
        return str(answer).strip() if answer else None
    except Exception:
        logger.warning("Geniffy could not answer a question", exc_info=True)
        return None


def context(user_id, question):
    """Memory context block for a question, or '' when unavailable."""
    try:
        space = _space(user_id)
        if space is None:
            return ""
        return space.context(str(question)[:500])
    except Exception:
        logger.warning("Geniffy could not load context", exc_info=True)
        return ""


# --- Note builders: short, non-identifying descriptions of farm activity ----

def note_analysis(filename, report, prediction):
    target = report.get("target_column") or "no target column"
    text = f"Uploaded the dataset '{filename}' for analysis (target: {target})."
    if prediction.get("available"):
        text += (
            f" The trend baseline predicted {prediction.get('predicted_value')}"
            f" with {prediction.get('confidence', 'medium')} confidence."
        )
    return text


def _r(value):
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return value


def note_yield(report):
    return (
        f"Estimated {report.get('crop')} yield near {report.get('place')}: "
        f"about {_r(report.get('perAcre'))} per acre, {_r(report.get('totalYield'))} in total "
        f"for {_r(report.get('areaAcres'))} acres (soil: {report.get('soil')}, "
        f"irrigation: {report.get('irrigation')}, pH {report.get('ph')})."
    )


def note_field_visit(payload, request_code):
    tests = ", ".join(str(t) for t in (payload.get("tests") or []))
    return (
        f"Requested a field visit ({request_code}) for the field "
        f"'{payload.get('fieldName')}' on {payload.get('visitDate')}; "
        f"diagnostic tests: {tests}."
    )


def note_order(order_id, total, item_count):
    return (
        f"Placed marketplace order #{order_id} with {item_count} item(s), "
        f"total amount {total:.2f}."
    )


def note_decision(result):
    rec = result.get("recommendation", {})
    return (
        f"Harvest decision for {result.get('quantityQtl')} quintals of {result.get('cropLabel')}: "
        f"{rec.get('label')} (expected net about Rs {rec.get('netValue', 0):,.0f}"
        + (f", hold about {rec.get('holdDays'):.0f} days" if rec.get("holdDays") else "")
        + ")."
    )
