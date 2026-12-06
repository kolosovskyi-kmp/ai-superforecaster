"""Prospective assignment for ordinary (single-submission) binary forecasts."""

from datetime import datetime, timezone
from hashlib import sha256

from operations import utc

TRIAL = "binary-reference-class-v1"
START = datetime(2026, 12, 7, tzinfo=timezone.utc)
STOP = datetime(2027, 1, 7, tzinfo=timezone.utc)

RESEARCH_NOTE = (
    "Within the current search and word budgets, look for a rate for the exact "
    "YES event by the specified deadline. If available, give its source, the "
    "numerator and denominator, what counted, and the follow-up period. If only "
    "a proxy is available, say how the event or time window differs. Distinguish "
    "figures supplied in the question from independently retrieved evidence. "
    "If a comparable rate is unknown, say so; do not invent one."
)
ROLE_NOTE = (
    "Distinguish a measured frequency from a judgmental prior. Check whether "
    "the reference class matches all YES conditions and the time horizon. "
    "Explain any adjustment for a proxy; do not treat a rate for eventual "
    "events as the rate by the deadline, or missing data as evidence for NO."
)


def evidence_arm(question):
    """No assignment for unsupported, undated, or out-of-period questions."""
    qid = getattr(question, "id_of_question", None)
    if getattr(question, "question_type", None) != "binary" or type(qid) is not int:
        return None
    slugs = getattr(question, "tournament_slugs", None) or ()
    if not any(s == "fall-futureeval-2026" or s == "minibench"
               or s.startswith("minibench-") for s in slugs if isinstance(s, str)):
        return None
    opened = utc(getattr(question, "open_time", None))
    if opened is None or not START <= opened < STOP:
        return None
    digest = sha256(f"{TRIAL}:{qid}".encode("ascii")).digest()
    return "matched" if digest[0] & 1 else "control"
