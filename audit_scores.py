"""Daily scores-only review. Read-only, paginated and bounded; no LLM calls."""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from audit_bot import get_json
from operations import utc

API = "https://www.metaculus.com/api/"
BOT_ID = 308654
PAGE_SIZE = 30
MAX_PAGES = 80
MAX_SECONDS = 360
DAYS = 30


def post_questions(post):
    """Use the same submission branches as the review library."""
    if post.get("question"):
        return [post["question"]]
    if post.get("group_of_questions"):
        return post["group_of_questions"].get("questions", [])
    if post.get("conditional"):
        return [post["conditional"][key] for key in ("question_yes", "question_no")
                if post["conditional"].get(key)]
    return []


def validate_post(post, cutoff):
    """Missing private fields must never become an apparently unscored forecast."""
    questions = post_questions(post)
    if not questions and not post.get("notebook"):
        raise RuntimeError(f"Post {post['id']} has no question data")
    for question in questions:
        resolved = utc(question.get("actual_resolve_time"))
        if resolved is None or resolved < cutoff:
            continue
        mine = question.get("my_forecasts")
        if (not isinstance(mine, dict) or "latest" not in mine
                or not isinstance(mine.get("score_data"), dict)):
            raise RuntimeError(
                f"Post {post['id']}, question {question.get('id')}: "
                "bulk API did not include private forecast/score fields"
            )


def collect(token, convert_post, *, now=None, read=get_json, pause=time.sleep,
            clock=time.monotonic, progress=None):
    """Return verified rows plus an explicit completeness record, even on a failed GET."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=DAYS)
    start = clock()
    rows = []
    seen_posts = set()
    seen_questions = set()
    meta = {
        "mode": "scores_only_bulk",
        "complete": False,
        "resolved_since": cutoff.isoformat(),
        "pages": 0,
        "posts_read": 0,
        "trace_comments_loaded": False,
        "error": None,
    }

    try:
        user = read(API + "users/me", token, "Token")
        if str(user.get("id")) != str(BOT_ID):
            raise RuntimeError("Metaculus token does not identify the forecasting bot")
        # Fetch all resolved posts forecasted by this bot, regardless of project slug
        # or scheduled resolution date. Apply the actual 30-day cutoff to questions.
        for page_index in range(MAX_PAGES):
            if clock() - start >= MAX_SECONDS:
                raise RuntimeError("Bulk review time budget exhausted")
            pause(2)
            params = {
                "forecaster_id": BOT_ID,
                "statuses": "resolved",
                "limit": PAGE_SIZE,
                "offset": page_index * PAGE_SIZE,
                "order_by": "-published_at",
                # The list serializer includes my_forecasts only with CP enabled.
                # Disable expensive optional fields without dropping user scores.
                "with_cp": "true",
                "include_descriptions": "false",
                "include_coherence": "false",
                "include_cp_history": "false",
            }
            response = read(API + "posts/?" + urlencode(params), token, "Token")
            page = response.get("results")
            if not isinstance(page, list) or len(page) > PAGE_SIZE:
                raise RuntimeError("Invalid bulk review page")
            for post in page:
                post_id = post["id"]
                if post_id in seen_posts:
                    raise RuntimeError(f"Duplicate post {post_id}; pagination changed during review")
                validate_post(post, cutoff)
                recent = any(utc(q.get("actual_resolve_time")) is not None
                             and utc(q["actual_resolve_time"]) >= cutoff
                             for q in post_questions(post))
                outcomes = [row for row in convert_post(post)
                            if row.actual_resolve_time is not None
                            and utc(row.actual_resolve_time) >= cutoff] if recent else []
                ids = [row.question_id for row in outcomes]
                if len(set(ids)) != len(ids) or seen_questions.intersection(ids):
                    raise RuntimeError(f"Duplicate question in post {post_id}")
                rows.extend(outcomes)
                seen_questions.update(ids)
                seen_posts.add(post_id)
                meta["posts_read"] = len(seen_posts)
            meta["pages"] += 1
            # Metaculus uses a countless paginator; its next link can remain
            # non-null on the final page. A short page can also reflect filtered
            # posts; read until an empty page rather than stopping early.
            if not page:
                meta["complete"] = True
                break
            if progress is not None:
                progress(rows, meta)
        else:
            raise RuntimeError("Bulk review pagination limit reached")
    except Exception as exc:
        # Only safe, controlled RuntimeError messages are retained in the artifact.
        meta["error"] = str(exc) if type(exc) is RuntimeError else type(exc).__name__
        meta["http_status"] = getattr(exc, "http_status", None)
    return rows, meta


def atomic_write(filename, content):
    path = Path(filename)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(path)


def write_review(rows, meta, now):
    # Reuse the locked review library's established JSON schema and scoring summary.
    from metaculus_bot_review.outcomes import OutcomeTable
    from metaculus_bot_review.summary import build_summary

    table = OutcomeTable(generated_at=now, user_id=BOT_ID, questions=rows)
    payload = table.model_dump(mode="json")
    payload["audit"] = dict(meta)
    atomic_write("review.json", json.dumps(payload, indent=2) + "\n")
    state = "COMPLETE" if meta["complete"] else "INCOMPLETE — do not use as a full score review"
    overview = (
        f"**Daily bulk score review: {state}**\n\n"
        f"- Posts read: {meta['posts_read']}; pages: {meta['pages']}\n"
        f"- Actual resolution cutoff: {meta['resolved_since']}\n"
        "- Official Metaculus scores; comment traces are not loaded by this daily job.\n"
    )
    if meta["error"]:
        overview += f"- Error: {meta['error']}\n"
    atomic_write("review.md", overview + "\n" + build_summary(table))


def main():
    from metaculus_bot_review.outcomes import outcomes_from_post

    now = datetime.now(timezone.utc)
    token = os.environ["METACULUS_TOKEN"]
    rows, meta = collect(token, outcomes_from_post, now=now,
                         progress=lambda rows, meta: write_review(rows, meta, now))
    write_review(rows, meta, now)
    print(f"Bulk review complete={meta['complete']}, posts={meta['posts_read']}, "
          f"questions={len(rows)}, pages={meta['pages']}")
    return 0 if meta["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
