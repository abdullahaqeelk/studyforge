"""
Unit tests for src/progress.py (SF-20).

Pure functions throughout: no filesystem, no model, no SF-18 import. The
readers are passed in, so this suite runs against
tests/fixtures/performance.py — the executable form of
docs/performance-contract.md — before SF-18 merges, and unchanged afterwards.
"""

import pytest

from fixtures import performance as fx
from progress import (MASTERED, PRACTISING, STRUGGLING, UNASSESSED,
                      ProgressError, build_progress, group_sessions,
                      summarise, topic_trend)


def readers(history=None, performance=None):
    """SF-18's two functions, stubbed from the shared fixtures."""
    history = fx.history() if history is None else history
    performance = fx.topic_performance() if performance is None else performance
    return (lambda document_id=None: list(history),
            lambda document_id=None: dict(performance))


def run(**over):
    return build_progress(*readers(**over))


def attempt(topics, score, max_score=5, *, timestamp, graded=True):
    return {"attempt_id": timestamp, "document_id": "d", "timestamp": timestamp,
            "question": "Q?", "question_type": "short_answer", "source_page": 1,
            "topics": list(topics), "graded": graded, "reason": None,
            "score": score, "max_score": max_score}


# --------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------

def test_summary_counts_every_attempt_but_scores_only_graded_ones():
    """Contract rule 3. A blank answer happened; it was not a wrong answer."""
    summary = run()["summary"]
    assert summary["total"] == len(fx.history())
    assert summary["graded"] + summary["ungraded"] == summary["total"]
    assert summary["ungraded"] == 2, "ungraded_attempt and blank_answer_attempt"


def test_summary_accuracy_ignores_ungraded_attempts():
    history = [attempt(["A"], 4, timestamp="2026-12-01T09:00:00.000000Z"),
               attempt(["A"], 0, timestamp="2026-12-01T09:01:00.000000Z", graded=False)]
    summary = summarise(history)
    assert (summary["score"], summary["max_score"]) == (4, 5)
    assert summary["accuracy"] == 0.8


def test_summary_counts_distinct_days_as_sessions():
    assert run()["summary"]["sessions"] == 3, "27, 28 and 29 November"


def test_summary_reports_the_first_and_last_practice():
    summary = run()["summary"]
    assert summary["first_practised"] < summary["last_practised"]


def test_an_empty_history_is_a_zeroed_view_not_an_error():
    view = build_progress(*readers(history=[], performance={}))
    assert view["summary"]["total"] == 0
    assert view["summary"]["accuracy"] == 0.0
    assert view["summary"]["first_practised"] is None
    assert view["topics"] == [] and view["sessions"] == []


# --------------------------------------------------------------------------
# Sessions
# --------------------------------------------------------------------------

def test_sessions_are_grouped_by_day_most_recent_first():
    dates = [s["date"] for s in run()["sessions"]]
    assert dates == sorted(dates, reverse=True)
    assert dates == ["2026-11-29", "2026-11-28", "2026-11-27"]


def test_attempts_within_a_session_read_forwards():
    """The day is a session: it should play in the order it happened."""
    for session in run()["sessions"]:
        stamps = [a["timestamp"] for a in session["attempts"]]
        assert stamps == sorted(stamps)


def test_a_session_of_only_ungraded_attempts_still_appears():
    history = [attempt(["A"], 0, timestamp="2026-12-02T09:00:00.000000Z", graded=False)]
    session = group_sessions(history)[0]
    assert (session["total"], session["graded"], session["ungraded"]) == (1, 0, 1)
    assert session["accuracy"] == 0.0


def test_session_totals_cover_only_graded_attempts():
    history = [attempt(["A"], 5, timestamp="2026-12-02T09:00:00.000000Z"),
               attempt(["A"], 0, timestamp="2026-12-02T09:05:00.000000Z", graded=False)]
    session = group_sessions(history)[0]
    assert (session["score"], session["max_score"], session["accuracy"]) == (5, 5, 1.0)


def test_an_unusable_timestamp_is_rejected():
    with pytest.raises(ProgressError, match="unusable timestamp"):
        group_sessions([attempt(["A"], 1, timestamp="2026")])


# --------------------------------------------------------------------------
# Trend
# --------------------------------------------------------------------------

def test_trend_is_unknown_below_four_graded_attempts():
    """One unlucky answer must not be able to call a topic declining."""
    history = [attempt(["A"], s, timestamp=f"2026-12-0{i+1}T09:00:00.000000Z")
               for i, s in enumerate([5, 5, 0])]
    assert topic_trend(history) == "unknown"


def test_trend_improves_when_the_later_half_is_better():
    history = [attempt(["A"], s, timestamp=f"2026-12-0{i+1}T09:00:00.000000Z")
               for i, s in enumerate([1, 1, 4, 5])]
    assert topic_trend(history) == "improving"


def test_trend_declines_when_the_later_half_is_worse():
    history = [attempt(["A"], s, timestamp=f"2026-12-0{i+1}T09:00:00.000000Z")
               for i, s in enumerate([5, 4, 1, 1])]
    assert topic_trend(history) == "declining"


def test_a_small_change_is_steady_not_movement():
    history = [attempt(["A"], s, timestamp=f"2026-12-0{i+1}T09:00:00.000000Z")
               for i, s in enumerate([3, 3, 3, 3])]
    assert topic_trend(history) == "steady"


def test_ungraded_attempts_do_not_count_towards_the_trend():
    """Five attempts, but only three marked — still not enough to judge."""
    history = [attempt(["A"], 1, timestamp="2026-12-01T09:00:00.000000Z"),
               attempt(["A"], 0, timestamp="2026-12-02T09:00:00.000000Z", graded=False),
               attempt(["A"], 5, timestamp="2026-12-03T09:00:00.000000Z"),
               attempt(["A"], 0, timestamp="2026-12-04T09:00:00.000000Z", graded=False),
               attempt(["A"], 5, timestamp="2026-12-05T09:00:00.000000Z")]
    assert topic_trend(history) == "unknown"


def test_an_odd_count_leaves_the_middle_attempt_out_of_both_halves():
    """Otherwise the middle attempt would weigh in both directions at once."""
    history = [attempt(["A"], s, timestamp=f"2026-12-0{i+1}T09:00:00.000000Z")
               for i, s in enumerate([0, 0, 5, 5, 5])]
    assert topic_trend(history) == "improving"


# --------------------------------------------------------------------------
# Topics
# --------------------------------------------------------------------------

def test_topics_are_ordered_weakest_first():
    """The view opens on what needs work, as SF-19 plans by."""
    assert [t["topic"] for t in run()["topics"]] == [
        "Operators", "Interpolation", "Routing"]


def test_each_topic_carries_its_aggregate_unchanged():
    operators = next(t for t in run()["topics"] if t["topic"] == "Operators")
    source = fx.topic_performance()["Operators"]
    assert (operators["attempts"], operators["score"], operators["max_score"]) == (
        source["attempts"], source["score"], source["max_score"])
    assert operators["accuracy"] == source["accuracy"]


def test_a_weak_topic_is_marked_struggling():
    view = build_progress(*readers(performance=fx.single_weak_topic()))
    assert next(t for t in view["topics"] if t["topic"] == "Operators")["standing"] == STRUGGLING


def test_a_strong_topic_with_enough_practice_is_mastered():
    view = build_progress(*readers(performance=fx.single_weak_topic()))
    assert next(t for t in view["topics"] if t["topic"] == "Interpolation")["standing"] == MASTERED


def test_one_lucky_answer_does_not_earn_mastery():
    performance = {"A": {"attempts": 1, "score": 5, "max_score": 5,
                         "accuracy": 1.0, "last_seen": "2026-12-01T09:00:00.000000Z"}}
    view = build_progress(*readers(history=[], performance=performance))
    assert view["topics"][0]["standing"] == PRACTISING


def test_a_topic_with_no_graded_attempts_is_unassessed():
    view = build_progress(*readers(history=[], performance=fx.zero_max_score_topic()))
    assert view["topics"][0]["standing"] == UNASSESSED
    assert view["topics"][0]["accuracy"] == 0.0, "rule 6: zero, never undefined"


def test_topic_order_is_stable_when_figures_tie():
    performance = {t: {"attempts": 2, "score": 4, "max_score": 10,
                       "accuracy": 0.4, "last_seen": "2026-12-01T09:00:00.000000Z"}
                   for t in ("Zebra", "Alpha", "Mango")}
    view = build_progress(*readers(history=[], performance=performance))
    assert [t["topic"] for t in view["topics"]] == ["Alpha", "Mango", "Zebra"]


def test_trend_matches_a_topic_across_capitalisations():
    """SF-18 keys the aggregate by casefold; the history may spell it either way."""
    history = [attempt(["ROUTING"], s, timestamp=f"2026-12-0{i+1}T09:00:00.000000Z")
               for i, s in enumerate([1, 1, 5, 5])]
    performance = {"Routing": {"attempts": 4, "score": 12, "max_score": 20,
                               "accuracy": 0.6, "last_seen": "2026-12-04T09:00:00.000000Z"}}
    view = build_progress(*readers(history=history, performance=performance))
    assert view["topics"][0]["trend"] == "improving"


# --------------------------------------------------------------------------
# Failure is surfaced, never shown as an empty history
# --------------------------------------------------------------------------

def test_a_reader_failure_propagates():
    """An unreadable history must not render as "you have never practised"."""
    def boom(document_id=None):
        raise RuntimeError("history unreadable")

    with pytest.raises(RuntimeError, match="history unreadable"):
        build_progress(boom, lambda document_id=None: {})


@pytest.mark.parametrize("bad", [None, {}, "attempts"])
def test_a_history_that_is_not_a_list_is_rejected(bad):
    with pytest.raises(ProgressError, match="must return a list"):
        build_progress(lambda document_id=None: bad, lambda document_id=None: {})


@pytest.mark.parametrize("bad", [None, [], "topics"])
def test_a_performance_reading_that_is_not_a_mapping_is_rejected(bad):
    with pytest.raises(ProgressError, match="must return a mapping"):
        build_progress(lambda document_id=None: [], lambda document_id=None: bad)


def test_the_document_id_is_passed_through_to_both_readers():
    seen = []
    build_progress(lambda document_id=None: (seen.append(("history", document_id)), [])[1],
                   lambda document_id=None: (seen.append(("performance", document_id)), {})[1],
                   "a3f9c21b8d4e6072")
    assert seen == [("history", "a3f9c21b8d4e6072"), ("performance", "a3f9c21b8d4e6072")]
