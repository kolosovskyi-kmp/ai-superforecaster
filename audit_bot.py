"""Read-only coverage/budget audit. Never calls an LLM or posts a forecast."""

import argparse
import json
import math
import os
import time
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from operations import normalize_budget, utc


def rate_limit_wait(retry_after, attempt):
    """Respect delay-seconds or an HTTP-date; use slower backoff without a valid hint."""
    value = (retry_after or "").strip()
    if value.isascii() and value.isdigit():
        # Treat huge integer strings as beyond our wait budget.
        digits = value.lstrip("0")
        return max(1, int(digits or "0")) if len(digits) <= 3 else math.inf
    if value:
        try:
            when = parsedate_to_datetime(value)
            if when.tzinfo is not None:
                return max(1, math.ceil(when.timestamp() - time.time()))
        except (TypeError, ValueError, OverflowError, OSError):
            pass
    return (15, 45)[attempt]


def get_json(url, token, scheme):
    allowed = "https://www.metaculus.com/api/" if scheme == "Token" else "https://openrouter.ai/api/v1/"
    if not url.startswith(allowed):
        raise ValueError("Audit request outside the expected API")
    request = Request(url, headers={"Authorization": f"{scheme} {token}",
                                   "Accept": "application/json"}, method="GET")
    waited = 0
    for attempt in range(3):
        delay = (1, 3, 0)[attempt]
        try:
            with urlopen(request, timeout=15) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code == 429 and attempt < 2:
                delay = rate_limit_wait((exc.headers or {}).get("Retry-After"), attempt)
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 2 or waited + delay > 90:
                error = RuntimeError(f"Read-only API request returned HTTP {exc.code}")
                error.http_status = exc.code
                raise error from None
        except (URLError, TimeoutError):
            if attempt == 2:
                raise RuntimeError("Read-only API unavailable after three attempts") from None
        time.sleep(delay)  # GET only; never retry a forecast submission.
        waited += delay


def list_posts(project, token, user_id=None):
    posts = []
    for offset in range(0, 2000, 100):
        params = {"tournaments": project, "limit": 100, "offset": offset,
                  "order_by": "-created_at", "with_cp": "false"}
        if user_id is not None:
            params["forecaster_id"] = user_id
        data = get_json("https://www.metaculus.com/api/posts/?" + urlencode(params), token, "Token")
        page = data.get("results", [])
        posts.extend(page)
        if len(page) < 100:
            return posts
    raise RuntimeError("Audit pagination exceeded 2,000 posts")


def question_rows(posts, forecasted_post_ids):
    rows = []
    seen = set()
    for post in posts:
        root = post.get("conditional") or post.get("question") or {}
        conditional = root.get("type") == "conditional" or "question_yes" in root
        questions = ([root.get("question_yes"), root.get("question_no")] if conditional
                     else [root] if root else [])
        questions = [question for question in questions if question]
        if post.get("group_of_questions"):
            questions.extend(post["group_of_questions"].get("questions", []))
        for question in questions:
            if question.get("id") in seen:
                continue
            seen.add(question.get("id"))
            mine = question.get("my_forecasts") or {}
            forecasted = bool(mine.get("history") or mine.get("latest"))
            if post["id"] in forecasted_post_ids and len(questions) == 1:
                forecasted = True
            rows.append({
                "post_id": post["id"], "question_id": question.get("id"),
                "type": question.get("type"), "status": question.get("status"),
                "open_time": question.get("open_time"),
                "close_time": question.get("scheduled_close_time"),
                "resolution_time": question.get("scheduled_resolve_time"),
                "forecasted": forecasted,
                "practice_title": "practice" in question.get("title", "").lower(),
            })
    return rows


def main(preflight=False):
    report = {"audit_utc": datetime.now(timezone.utc).isoformat(), "errors": []}
    router_key = os.environ.get("OPENROUTER_API_KEY", "")
    try:
        key = get_json("https://openrouter.ai/api/v1/key", router_key, "Bearer")["data"]
        report["budget"] = normalize_budget(key)
        report["openrouter"] = {name: key.get(name) for name in (
            "limit", "limit_remaining", "limit_reset", "usage", "usage_daily",
            "usage_weekly", "usage_monthly", "expires_at", "include_byok_in_limit")}
        effective = key.get("effective_budget")
        if isinstance(effective, dict):
            report["openrouter"]["effective_budget"] = {name: effective.get(name) for name in (
                "limit_usd", "remaining_usd", "spend_usd", "reset_interval", "resets_at")}
    except Exception as exc:
        report["errors"].append({"area": "openrouter", "error_type": type(exc).__name__})

    token = os.environ.get("METACULUS_TOKEN", "")
    try:
        user = get_json("https://www.metaculus.com/api/users/me", token, "Token")
        report["bot"] = {"id": user["id"], "username": user.get("username")}
        if int(user["id"]) != 308654:
            raise ValueError("Token belongs to a different bot; coverage audit stopped")
        report["projects"] = {}
        for project in ("fall-futureeval-2026", "minibench"):
            try:
                posts = list_posts(project, token)
                predicted = list_posts(project, token, user["id"])
                predicted_ids = {post["id"] for post in predicted}
                rows = question_rows(posts, predicted_ids)
                missing_closed = [row for row in rows if not row["forecasted"]
                                  and row["status"] in {"closed", "resolved"}
                                  and not row["practice_title"]]
                report["projects"][project] = {
                    "listed_posts": len(posts), "forecasted_posts": len(predicted_ids),
                    "listed_questions": len(rows),
                    "forecasted_questions": sum(row["forecasted"] for row in rows),
                    "status_counts": dict(Counter(row["status"] for row in rows)),
                    "missing_closed_nonpractice_title_count": len(missing_closed),
                    "missing_closed_post_ids": sorted({row["post_id"] for row in missing_closed}),
                    "questions": rows,
                }
            except Exception as exc:
                report["errors"].append({
                    "area": "metaculus_project", "project": project,
                    "error_type": type(exc).__name__,
                    "http_status": getattr(exc, "http_status", None),
                })
                print(f"::warning::Coverage of {project} is unknown; other projects continue")
    except Exception as exc:
        report["errors"].append({"area": "metaculus", "error_type": type(exc).__name__})

    now = datetime.now(timezone.utc)
    baseline = utc(os.getenv("MONITORING_SINCE", "2026-10-16T12:00:00Z"))
    pending, recent_missing = [], []
    for project in report.get("projects", {}).values():
        for row in project["questions"]:
            opened, closed = utc(row["open_time"]), utc(row["close_time"])
            if row["practice_title"] or row["forecasted"]:
                continue
            if row["status"] == "open" and opened and closed and opened <= now < closed:
                pending.append(row)
            elif closed and baseline <= closed <= now and row["status"] in {"closed", "resolved"}:
                recent_missing.append(row)
    report["pending_open"] = pending
    report["missing_since_monitoring_baseline"] = recent_missing
    report["monitoring_since"] = baseline.isoformat()
    output = Path(os.getenv("BOT_AUDIT_OUTPUT", "bot_audit.json"))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    # No live question text or probabilities in monitoring output.
    print("READ_ONLY_AUDIT_RESULT " + json.dumps(report))
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as file:
            file.write("### Read-only coverage and credit check\n\n")
            file.write("No model calls or forecast submissions.\n\n")
            file.write("| Project | Forecasted questions | Listed questions | Closed without forecast |\n")
            file.write("|---|---:|---:|---:|\n")
            for name, project in report.get("projects", {}).items():
                file.write(f"| {name} | {project['forecasted_questions']} | {project['listed_questions']} | {project['missing_closed_nonpractice_title_count']} |\n")
            file.write(f"\nAmong successfully read projects: open without forecast: **{len(pending)}**. Closed without forecast since {baseline.isoformat()}: **{len(recent_missing)}**.\n\n")
            budget = report.get("budget", {})
            file.write(f"Remaining credit: **{budget.get('remaining_usd', 'unknown')} USD**; cumulative account spend: **{budget.get('spend_usd', 'unknown')} USD**.\n")
            if report["errors"]:
                file.write(f"\nAPI check errors: {report['errors']}\n")
    # Independent score review is safe after a partial project read, but never
    # after identity failure, loss of all coverage, or an unexpected exception.
    partial_project_read = bool(report.get("projects") and report["errors"]) and all(
        error["area"] == "metaculus_project" for error in report["errors"])
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
            file.write(f"partial_project_read={'true' if partial_project_read else 'false'}\n")
            file.write(f"has_pending={'true' if pending else 'false'}\n")
            file.write(f"pending_count={len(pending)}\n")
    metaculus_failed = any(error["area"] == "metaculus" for error in report["errors"])
    no_project_succeeded = not report.get("projects")
    if metaculus_failed or no_project_succeeded or (not preflight and report["errors"]):
        raise SystemExit(1)
    if not preflight and recent_missing:
        print("::warning::Questions have closed without a forecast since the monitoring baseline")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight", action="store_true", help="Set pending-question outputs; never call an LLM")
    args = parser.parse_args()
    main(preflight=args.preflight)
