"""
Unit tests for src/performance.py (SF-18).

No model call and no network: attempts are written under tmp_path, so the
repository's own .progress/ is never touched. The fixtures in
tests/fixtures/performance.py are the contract's executable form; these tests
check that the implementation produces what SF-19 and SF-20 were built against.
"""

import json

import pytest

from performance import (PerformanceError, attempt_history, record_attempt,
                         topic_performance)

TEXT = "The backward difference operator computes f(x) minus f(x minus h)."

STORE = {
    "document_id": "a3f9c21b8d4e6072",
    "chunks": [
        {"chunk_id": 7, "page": 4, "text": TEXT, "topics": ["Interpolation", "Operators"]},
        {"chunk_id": 8, "page": 4, "text": "nabla f(x)", "topics": ["Operators"]},
        {"chunk_id": 9, "page": 7, "text": "routing tables", "topics": ["Routing"]},
        {"chunk_id": 10, "page": 9, "text": "untagged passage"},
    ],
}


def question(**over):
    base = {"question": "What does the backward difference operator compute?",
            "question_type": "short_answer", "source_page": 4, "source_evidence": []}
    base.update(over)
    return base


def graded(score=3, covered=((7, "a difference"),), missed=((8, "the preceding value"),)):
    return {
        "question": "What does the backward difference operator compute?",
        "answer": "It finds the difference between two values.",
        "source_page": 4, "graded": True, "reason": None,
        "score": score, "max_score": 5,
        "covered": [{"chunk_id": c, "page": 4, "point": p} for c, p in covered],
        "missed": [{"chunk_id": c, "page": 4, "point": p} for c, p in missed],
    }


def ungraded(reason="No passage on page 4 cleared the similarity floor."):
    return {"question": "Q?", "answer": "No idea", "source_page": 4,
            "graded": False, "reason": reason, "score": 0, "max_score": 5,
            "covered": [], "missed": []}


# --------------------------------------------------------------------------
# Recording
# --------------------------------------------------------------------------

def test_an_attempt_carries_the_topics_its_mark_rested_on(tmp_path):
    attempt = record_attempt(graded(), question(), STORE, tmp_path)
    assert attempt["topics"] == ["Interpolation", "Operators"]
    assert attempt["score"] == 3 and attempt["max_score"] == 5


def test_every_contract_field_is_present(tmp_path):
    attempt = record_attempt(graded(), question(), STORE, tmp_path)
    assert set(attempt) == {
        "attempt_id", "document_id", "timestamp", "question", "question_type",
        "source_page", "topics", "graded", "reason", "score", "max_score"}


def test_each_attempt_is_its_own_file(tmp_path):
    """Contract storage: no read-modify-write, so concurrent writers cannot
    drop each other's attempts."""
    for _ in range(3):
        record_attempt(graded(), question(), STORE, tmp_path)
    assert len(list(tmp_path.glob("*.json"))) == 3


def test_a_stored_attempt_round_trips_as_json(tmp_path):
    attempt = record_attempt(graded(), question(), STORE, tmp_path)
    written = json.loads((tmp_path / f"{attempt['attempt_id']}.json").read_text())
    assert written == attempt


def test_no_temporary_file_is_left_behind(tmp_path):
    record_attempt(graded(), question(), STORE, tmp_path)
    assert not list(tmp_path.glob(".tmp-*"))


# --------------------------------------------------------------------------
# Topic resolution — the contract's three-step order
# --------------------------------------------------------------------------

def test_step_one_uses_the_results_own_evidence(tmp_path):
    attempt = record_attempt(graded(covered=((9, "routing"),), missed=()),
                             question(source_evidence=[{"chunk_id": 7, "page": 4}]),
                             STORE, tmp_path)
    assert attempt["topics"] == ["Routing"], "the result's evidence wins over the question's"


def test_step_two_falls_back_to_the_questions_evidence_for_a_blank_answer(tmp_path):
    """grade_answer() returns empty covered and missed for a blank submission,
    so without this fallback a blank answer against a grounded question would
    record no topics at all."""
    attempt = record_attempt(
        dict(ungraded(reason="No answer was submitted."), covered=[], missed=[]),
        question(source_evidence=[{"chunk_id": 9, "page": 7, "quote": "routing tables"}]),
        STORE, tmp_path)
    assert attempt["graded"] is False
    assert attempt["topics"] == ["Routing"], "ungraded attempts may still carry topics"


def test_step_three_records_no_topics_when_nothing_is_grounded(tmp_path):
    attempt = record_attempt(ungraded(), question(source_evidence=[]), STORE, tmp_path)
    assert attempt["topics"] == []


def test_an_untagged_chunk_contributes_no_topic(tmp_path):
    attempt = record_attempt(graded(covered=((10, "untagged"),), missed=()),
                             question(), STORE, tmp_path)
    assert attempt["topics"] == []


def test_topics_are_deduplicated_case_insensitively(tmp_path):
    store = dict(STORE, chunks=[
        {"chunk_id": 1, "page": 1, "text": "a", "topics": ["Operators"]},
        {"chunk_id": 2, "page": 1, "text": "b", "topics": ["OPERATORS"]},
    ])
    attempt = record_attempt(graded(covered=((1, "x"),), missed=((2, "y"),)),
                             question(), store, tmp_path)
    assert attempt["topics"] == ["Operators"]


# --------------------------------------------------------------------------
# Scoring — contract rule 2
# --------------------------------------------------------------------------

def test_a_correct_multiple_choice_answer_scores_one_not_five(tmp_path):
    """One bit of evidence against a five-point rubric. At equal weight a lucky
    guess would outrank a marked written answer in SF-19's ordering."""
    result = {"submitted_option": 2, "correct_option": 2, "is_correct": True,
              "source_page": 7}
    attempt = record_attempt(result, question(
        question_type="multiple_choice", source_page=7,
        source_evidence=[{"chunk_id": 9, "page": 7}]), STORE, tmp_path)
    assert (attempt["score"], attempt["max_score"]) == (1, 1)
    assert attempt["graded"] is True, "a marked MCQ is graded by definition"


def test_an_incorrect_multiple_choice_answer_scores_zero_of_one(tmp_path):
    result = {"submitted_option": 0, "correct_option": 2, "is_correct": False,
              "source_page": 7}
    attempt = record_attempt(result, question(
        question_type="multiple_choice", source_page=7,
        source_evidence=[{"chunk_id": 9, "page": 7}]), STORE, tmp_path)
    assert (attempt["score"], attempt["max_score"]) == (0, 1)


def test_an_ungraded_attempt_scores_zero_and_keeps_its_reason(tmp_path):
    attempt = record_attempt(ungraded(), question(), STORE, tmp_path)
    assert attempt["score"] == 0
    assert "similarity floor" in attempt["reason"]


# --------------------------------------------------------------------------
# Aggregation
# --------------------------------------------------------------------------

def test_an_attempt_spanning_two_topics_counts_once_for_each(tmp_path):
    """Rule 5: per-topic totals deliberately do not sum to the overall score."""
    record_attempt(graded(score=3), question(), STORE, tmp_path)
    performance = topic_performance(STORE["document_id"], tmp_path)
    assert performance["Interpolation"]["score"] == 3
    assert performance["Operators"]["score"] == 3


def test_ungraded_attempts_are_excluded_even_when_tagged(tmp_path):
    """Rule 3, and the case @coder-og raised: 'graded' is the only filter, so a
    tagged ungraded attempt must not reach the aggregate."""
    record_attempt(graded(score=4, covered=((9, "routing"),), missed=()),
                   question(source_page=7), STORE, tmp_path)
    record_attempt(dict(ungraded(reason="No answer was submitted."), covered=[], missed=[]),
                   question(source_evidence=[{"chunk_id": 9, "page": 7}]), STORE, tmp_path)

    routing = topic_performance(STORE["document_id"], tmp_path)["Routing"]
    assert routing["attempts"] == 1, "the ungraded attempt must not count"
    assert (routing["score"], routing["max_score"]) == (4, 5)


def test_accuracy_is_score_over_max_score(tmp_path):
    record_attempt(graded(score=3), question(), STORE, tmp_path)
    record_attempt(graded(score=5, covered=((7, "a"),), missed=()), question(), STORE, tmp_path)
    assert topic_performance(STORE["document_id"], tmp_path)["Interpolation"] == {
        "attempts": 2, "score": 8, "max_score": 10, "accuracy": 0.8,
        "last_seen": pytest.approx(
            topic_performance(STORE["document_id"], tmp_path)["Interpolation"]["last_seen"])}


def test_accuracy_is_zero_never_undefined(tmp_path):
    """Rule 6. SF-19 sorts on this and must not special-case a missing value."""
    record_attempt(graded(score=0, covered=((7, "a"),), missed=()), question(), STORE, tmp_path)
    assert topic_performance(STORE["document_id"], tmp_path)["Interpolation"]["accuracy"] == 0.0


def test_another_document_is_excluded_when_scoped(tmp_path):
    record_attempt(graded(), question(), STORE, tmp_path)
    record_attempt(graded(), question(), dict(STORE, document_id="ffffffffffffffff"), tmp_path)
    assert topic_performance("a3f9c21b8d4e6072", tmp_path)["Interpolation"]["attempts"] == 1
    assert topic_performance(None, tmp_path)["Interpolation"]["attempts"] == 2


def test_nothing_practised_is_an_empty_dict_not_an_error(tmp_path):
    assert topic_performance(None, tmp_path) == {}


# --------------------------------------------------------------------------
# History — SF-20's input
# --------------------------------------------------------------------------

def test_history_is_most_recent_first(tmp_path):
    first = record_attempt(graded(), question(), STORE, tmp_path)
    second = record_attempt(graded(), question(), STORE, tmp_path)
    ids = [a["attempt_id"] for a in attempt_history(directory=tmp_path)]
    assert ids[0] == second["attempt_id"] and ids[-1] == first["attempt_id"]


def test_history_includes_ungraded_attempts(tmp_path):
    """They are part of what the student did; only the aggregates exclude them."""
    record_attempt(ungraded(), question(), STORE, tmp_path)
    assert len(attempt_history(directory=tmp_path)) == 1


def test_history_limit_and_document_scope(tmp_path):
    for _ in range(3):
        record_attempt(graded(), question(), STORE, tmp_path)
    record_attempt(graded(), question(), dict(STORE, document_id="ffffffffffffffff"), tmp_path)
    assert len(attempt_history(directory=tmp_path)) == 4
    assert len(attempt_history(limit=2, directory=tmp_path)) == 2
    assert len(attempt_history("a3f9c21b8d4e6072", directory=tmp_path)) == 3


@pytest.mark.parametrize("bad", [0, -1, "2", 1.5])
def test_a_bad_limit_is_rejected(bad, tmp_path):
    with pytest.raises(PerformanceError, match="positive integer"):
        attempt_history(limit=bad, directory=tmp_path)


# --------------------------------------------------------------------------
# Bad input and unreadable history
# --------------------------------------------------------------------------

def test_a_corrupt_attempt_raises_rather_than_being_skipped(tmp_path):
    """A silently dropped attempt is a wrong aggregate, and a wrong aggregate
    sends the student to practise the wrong topic."""
    record_attempt(graded(), question(), STORE, tmp_path)
    (tmp_path / "broken.json").write_text("{ not json", encoding="utf-8")
    with pytest.raises(PerformanceError, match="broken.json"):
        topic_performance(None, tmp_path)


def test_a_record_that_is_not_an_attempt_raises(tmp_path):
    (tmp_path / "x.json").write_text('{"unrelated": true}', encoding="utf-8")
    with pytest.raises(PerformanceError, match="not a valid record"):
        attempt_history(directory=tmp_path)


@pytest.mark.parametrize("over,match", [
    ({"question": ""}, "carry its text"),
    ({"question_type": "essay"}, "Unknown question_type"),
    ({"source_page": 0}, "positive source_page"),
])
def test_malformed_questions_are_rejected(over, match, tmp_path):
    with pytest.raises(PerformanceError, match=match):
        record_attempt(graded(), question(**over), STORE, tmp_path)


def test_a_store_without_a_document_id_is_rejected(tmp_path):
    with pytest.raises(PerformanceError, match="document_id"):
        record_attempt(graded(), question(), {"chunks": []}, tmp_path)


def test_a_score_outside_the_scale_is_rejected(tmp_path):
    with pytest.raises(PerformanceError, match="between 0 and 5"):
        record_attempt(graded(score=9), question(), STORE, tmp_path)


def test_an_ungraded_result_without_a_reason_is_rejected(tmp_path):
    with pytest.raises(PerformanceError, match="must say why"):
        record_attempt(ungraded(reason=""), question(), STORE, tmp_path)


def test_nothing_is_written_when_the_input_is_rejected(tmp_path):
    with pytest.raises(PerformanceError):
        record_attempt(graded(), question(question=""), STORE, tmp_path)
    assert not list(tmp_path.glob("*.json"))


# --------------------------------------------------------------------------
# Review findings — @coder-og on PR #18
# --------------------------------------------------------------------------

def test_a_staging_file_is_not_read_as_an_attempt(tmp_path):
    """pathlib's glob matches dotfiles, so a ".tmp-*.json" left by an
    interrupted write was being read as a record and raised on every call."""
    record_attempt(graded(), question(), STORE, tmp_path)
    (tmp_path / ".tmp-interrupted.json").write_text("", encoding="utf-8")

    assert len(attempt_history(directory=tmp_path)) == 1
    assert topic_performance(STORE["document_id"], tmp_path)["Interpolation"]["attempts"] == 1


def test_an_interrupted_write_leaves_nothing_the_reader_can_see(tmp_path):
    """The staging file must not end in .json at all, so even a reader that
    does not filter dotfiles cannot pick one up."""
    record_attempt(graded(), question(), STORE, tmp_path)
    assert [p.name for p in tmp_path.glob("*.json")] != []
    assert not list(tmp_path.glob(".tmp-*.json"))


def test_one_topic_in_two_capitalisations_is_a_single_aggregate(tmp_path):
    """SF-13 may label one chunk "Routing" and another "routing". Keying the
    aggregate by the label as written split them in two, and SF-19's
    case-insensitive lookup then saw only one of the pair."""
    store = dict(STORE, chunks=[
        {"chunk_id": 1, "page": 1, "text": "a", "topics": ["Routing"]},
        {"chunk_id": 2, "page": 2, "text": "b", "topics": ["routing"]},
    ])
    record_attempt(graded(score=0, covered=((1, "p"),), missed=()), question(), store, tmp_path)
    record_attempt(graded(score=5, covered=((2, "p"),), missed=()), question(), store, tmp_path)

    performance = topic_performance(STORE["document_id"], tmp_path)
    assert len(performance) == 1, f"one topic, not {sorted(performance)}"
    entry = performance["Routing"]
    assert (entry["attempts"], entry["score"], entry["max_score"]) == (2, 5, 10)
    assert entry["accuracy"] == 0.5


def test_the_first_spelling_encountered_becomes_the_display_label(tmp_path):
    store = dict(STORE, chunks=[
        {"chunk_id": 1, "page": 1, "text": "a", "topics": ["ROUTING"]},
        {"chunk_id": 2, "page": 2, "text": "b", "topics": ["Routing"]},
    ])
    record_attempt(graded(score=1, covered=((1, "p"),), missed=()), question(), store, tmp_path)
    record_attempt(graded(score=1, covered=((2, "p"),), missed=()), question(), store, tmp_path)
    assert list(topic_performance(STORE["document_id"], tmp_path)) == ["ROUTING"]


def _raw_attempt(directory, attempt_id, timestamp, score=1):
    """Write an attempt file directly, so a stored timestamp precision can be chosen."""
    (directory / f"{attempt_id}.json").write_text(json.dumps({
        "attempt_id": attempt_id, "document_id": STORE["document_id"],
        "timestamp": timestamp, "question": "Q?", "question_type": "short_answer",
        "source_page": 4, "topics": ["Routing"], "graded": True, "reason": None,
        "score": score, "max_score": 5}), encoding="utf-8")


def test_mixed_timestamp_precision_orders_history_correctly(tmp_path):
    """Raised by @coder-og on PR #18.

    Records written before microsecond timestamps end in "SSZ". Against
    "SS.ffffffZ" the two differ first at 'Z' versus '.', and '.' is the lower
    codepoint — so within the same second the newer fractional timestamp
    sorted first, reversing history and making max() return the older record.
    """
    _raw_attempt(tmp_path, "older", "2026-12-01T11:00:00Z")
    _raw_attempt(tmp_path, "newer", "2026-12-01T11:00:00.100000Z")

    assert [a["attempt_id"] for a in attempt_history(directory=tmp_path)] == ["newer", "older"]


def test_mixed_timestamp_precision_reports_the_later_last_seen(tmp_path):
    _raw_attempt(tmp_path, "older", "2026-12-01T11:00:00Z")
    _raw_attempt(tmp_path, "newer", "2026-12-01T11:00:00.100000Z")

    assert (topic_performance(STORE["document_id"], tmp_path)["Routing"]["last_seen"]
            == "2026-12-01T11:00:00.100000Z")


def test_an_old_timestamp_is_normalised_on_read(tmp_path):
    _raw_attempt(tmp_path, "old", "2026-12-01T11:00:00Z")
    assert attempt_history(directory=tmp_path)[0]["timestamp"] == "2026-12-01T11:00:00.000000Z"


def test_a_record_without_a_usable_timestamp_raises(tmp_path):
    (tmp_path / "x.json").write_text('{"attempt_id": "x", "timestamp": null}', encoding="utf-8")
    with pytest.raises(PerformanceError, match="not a valid record"):
        attempt_history(directory=tmp_path)
