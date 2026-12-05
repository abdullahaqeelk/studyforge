"""
StudyForge — session history and progress view (SF-20).

Turns SF-18's stored attempts into what a student is shown about their own
practice: a session timeline, per-topic standing, and the direction each topic
is moving. SF-19 reads the same records to decide what to serve next; this
module decides what to display.

Everything here is pure. It reads nothing from disk and calls no model: the
caller passes SF-18's `attempt_history` and `topic_performance` in, the same
way SF-19's `plan_practice` takes its reader. That is what lets this be built
and tested against `tests/fixtures/performance.py` before SF-18 merges, and it
keeps the display layer out of the storage layer.

Two decisions worth stating.

Ungraded attempts appear in the timeline and are excluded from every figure.
A blank answer or a retrieval miss is part of what the student did, so hiding
it would misrepresent the session, but counting it would say they got
something wrong when nothing was marked (contract rule 3).

Trend is measured over graded attempts within a topic, oldest to newest, by
comparing the first half with the second. It needs at least four so that one
unlucky answer cannot flip a topic to "declining"; below that the honest
answer is that there is not yet enough practice to say.

Usage:

    from performance import attempt_history, topic_performance
    from progress import build_progress

    view = build_progress(attempt_history, topic_performance, document_id)
    view["summary"]["accuracy"]      # 0.62
    view["topics"][0]["trend"]       # "improving"
    view["sessions"][0]["attempts"]  # most recent day first
"""

from __future__ import annotations

from collections import defaultdict
from typing import Callable

from config import StudyForgeError
from performance import aggregate_topics

# Fewer graded attempts than this in a topic and no direction is reported.
# Three lets a single bad answer dominate; four is the smallest split that
# compares two against two.
MIN_ATTEMPTS_FOR_TREND = 4

# How far the two halves must differ before it is called movement rather than
# noise. Ten percentage points on a five-point rubric is half a mark.
TREND_THRESHOLD = 0.10

MASTERED, PRACTISING, STRUGGLING, UNASSESSED = (
    "mastered", "practising", "struggling", "unassessed")

# Boundaries on accuracy. A topic only reaches "mastered" with enough graded
# attempts behind it, so one correct answer cannot award it.
MASTERY_ACCURACY = 0.85
MASTERY_MIN_ATTEMPTS = 3
STRUGGLING_ACCURACY = 0.50


class ProgressError(StudyForgeError):
    """The stored attempts could not be turned into a progress view."""


def _day_of(timestamp: str) -> str:
    """The calendar day an attempt belongs to, as YYYY-MM-DD."""
    if not isinstance(timestamp, str) or len(timestamp) < 10:
        raise ProgressError(f"Attempt has an unusable timestamp: {timestamp!r}")
    return timestamp[:10]


def _accuracy(score: int, max_score: int) -> float:
    """Zero rather than undefined when nothing has been marked (contract rule 6)."""
    return round(score / max_score, 4) if max_score else 0.0


def _standing(accuracy: float, attempts: int) -> str:
    if attempts == 0:
        return UNASSESSED
    if accuracy >= MASTERY_ACCURACY and attempts >= MASTERY_MIN_ATTEMPTS:
        return MASTERED
    if accuracy < STRUGGLING_ACCURACY:
        return STRUGGLING
    return PRACTISING


def topic_trend(attempts: list[dict]) -> str:
    """Direction of travel within one topic: improving, steady, declining, or unknown.

    Args:
        attempts: that topic's graded attempts, oldest first.

    Returns:
        "unknown" below MIN_ATTEMPTS_FOR_TREND, otherwise a comparison of the
        first half against the second. An odd count leaves the middle attempt
        out of both halves rather than letting it weigh twice.
    """
    graded = [a for a in attempts if a.get("graded")]
    if len(graded) < MIN_ATTEMPTS_FOR_TREND:
        return "unknown"

    half = len(graded) // 2
    earlier, later = graded[:half], graded[-half:]

    def rate(group):
        return _accuracy(sum(a.get("score", 0) for a in group),
                         sum(a.get("max_score", 0) for a in group))

    # Rounded to the same precision the rates carry before it is compared.
    # Unrounded, 0.4 - 0.3 is 0.10000000000000003 while 0.2 - 0.1 is exactly
    # 0.1, so two identical ten-point moves fell on opposite sides of the
    # threshold. Exactly TREND_THRESHOLD is steady, in both directions.
    change = round(rate(later) - rate(earlier), 4)
    if change > TREND_THRESHOLD:
        return "improving"
    if change < -TREND_THRESHOLD:
        return "declining"
    return "steady"


def group_sessions(attempts: list[dict]) -> list[dict]:
    """Group attempts into practice sessions by calendar day, most recent first.

    Args:
        attempts: attempts in any order; typically SF-18's history.

    Returns:
        One entry per day, each with its date, the attempts in it (oldest first
        within the day, so a session reads forwards), and the day's graded
        totals. A day of nothing but ungraded attempts still appears, with zero
        counted — the student practised, the system could not mark it.
    """
    by_day: dict[str, list[dict]] = defaultdict(list)
    for attempt in attempts:
        by_day[_day_of(attempt.get("timestamp", ""))].append(attempt)

    sessions = []
    for date in sorted(by_day, reverse=True):
        day = sorted(by_day[date], key=lambda a: a["timestamp"])
        graded = [a for a in day if a.get("graded")]
        score = sum(a.get("score", 0) for a in graded)
        max_score = sum(a.get("max_score", 0) for a in graded)
        sessions.append({
            "date": date,
            "attempts": day,
            "total": len(day),
            "graded": len(graded),
            "ungraded": len(day) - len(graded),
            "score": score,
            "max_score": max_score,
            "accuracy": _accuracy(score, max_score),
        })
    return sessions


def summarise(attempts: list[dict]) -> dict:
    """Headline figures for the whole history.

    Ungraded attempts count towards `total` and `ungraded` and towards nothing
    else: the student answered, so it happened, but nothing was marked.
    """
    graded = [a for a in attempts if a.get("graded")]
    score = sum(a.get("score", 0) for a in graded)
    max_score = sum(a.get("max_score", 0) for a in graded)
    days = {_day_of(a.get("timestamp", "")) for a in attempts}
    return {
        "total": len(attempts),
        "graded": len(graded),
        "ungraded": len(attempts) - len(graded),
        "score": score,
        "max_score": max_score,
        "accuracy": _accuracy(score, max_score),
        "sessions": len(days),
        "first_practised": min((a["timestamp"] for a in attempts), default=None),
        "last_practised": max((a["timestamp"] for a in attempts), default=None),
    }


def build_progress(
    read_history: Callable[..., list[dict]],
    document_id: str | None = None,
) -> dict:
    """Assemble everything SF-21 renders for the progress view.

    Args:
        read_history: SF-18's `attempt_history`. Called once; every figure in
            the view is derived from that single snapshot, so the summary, the
            sessions and the topic rows cannot describe different sets of
            attempts. Reading the aggregate separately would straddle a
            submission landing mid-build.
        document_id: restrict to one document, or None for everything the
            student has practised.

    Returns:
        {"summary": ..., "topics": [...], "sessions": [...]}. Topics are
        ordered weakest first, so the view opens on what needs work — the same
        ordering principle SF-19 plans by, though it is computed here from the
        aggregate rather than from the planner.

        An empty history returns the same shape with zeroed figures and empty
        lists. A student who has not practised yet is not an error.

    Raises:
        ProgressError: an attempt carries an unusable timestamp.
        StudyForgeError: whatever the readers raise. Errors are not swallowed —
        an unreadable history must not be shown as an empty one, which would
        read as "you have never practised".
    """
    attempts = read_history(document_id)
    if not isinstance(attempts, list):
        raise ProgressError("attempt_history must return a list of attempts.")
    # Aggregated from the attempts just read, using SF-18's own function, so
    # there is one snapshot and no second implementation to drift from it.
    performance = aggregate_topics(attempts, document_id)

    # Oldest first for trend; the aggregate itself is order-independent.
    chronological = sorted(attempts, key=lambda a: a.get("timestamp", ""))
    by_topic: dict[str, list[dict]] = defaultdict(list)
    for attempt in chronological:
        for label in attempt.get("topics") or []:
            by_topic[label.casefold()].append(attempt)

    topics = []
    for label, record in performance.items():
        accuracy = record.get("accuracy", 0.0)
        attempts_count = record.get("attempts", 0)
        topics.append({
            "topic": label,
            "attempts": attempts_count,
            "score": record.get("score", 0),
            "max_score": record.get("max_score", 0),
            "accuracy": accuracy,
            "last_seen": record.get("last_seen"),
            "standing": _standing(accuracy, attempts_count),
            "trend": topic_trend(by_topic.get(label.casefold(), [])),
        })

    # Weakest first; ties broken by least practised, then alphabetically so the
    # order never depends on dictionary insertion.
    topics.sort(key=lambda t: (t["accuracy"], t["attempts"], t["topic"].casefold()))

    return {
        "summary": summarise(attempts),
        "topics": topics,
        "sessions": group_sessions(attempts),
    }
