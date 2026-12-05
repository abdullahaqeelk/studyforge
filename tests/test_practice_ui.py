"""
The practice and progress interface (SF-21), driven through Streamlit itself.

session.py's own suite covers what submitting an answer *does*. What is tested
here is the thing only the interface can get wrong: Streamlit re-runs the whole
script on every interaction, so an answer must be marked exactly once however
many times the page re-runs afterwards. Before SF-21 the interface marked a
chosen option inline, which was free; now that submitting also writes to the
student's history, the same shape would add one attempt per re-run and quietly
inflate every figure in the progress view.
"""

from io import BytesIO
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import pipeline
import session

APP = str(Path(__file__).parents[1] / "src" / "app.py")
STORE = {"document_id": "a3f9c21b8d4e6072", "chunks": []}


def short_answer(**over):
    return {"question": "Why is UDP connectionless?", "question_type": "short_answer",
            "source_page": 3, "grounded": True, "grounding_warning": None,
            "source_evidence": [{"page": 3, "chunk_id": 4,
                                 "quote": "UDP sends without a handshake."}],
            **over}


def outcome(**over):
    return {"graded": True, "score": 4, "max_score": 5, "reason": None,
            "feedback": "You covered the handshake but not retransmission.",
            "cited_pages": [3], "covered": [], "missed": [],
            "is_correct": None, "correct_option": None,
            "recorded": True, "record_error": None, **over}


@pytest.fixture
def practice(monkeypatch):
    """An app with one uploaded document and a generated question."""
    upload = BytesIO(b"%PDF-1.4 lecture bytes")
    upload.name = "lecture.pdf"
    monkeypatch.setattr(st, "file_uploader", lambda *a, **k: upload)
    monkeypatch.setattr(session, "open_document", lambda path: STORE)
    monkeypatch.setattr(session, "progress", lambda *a, **k: {
        "summary": {"total": 0, "graded": 0, "ungraded": 0, "score": 0,
                    "max_score": 0, "accuracy": 0.0, "sessions": 0,
                    "first_practised": None, "last_practised": None},
        "topics": [], "sessions": []})
    return monkeypatch


def generate(monkeypatch, questions):
    monkeypatch.setattr(pipeline, "generate_from_pdf", lambda path: questions)
    app = AppTest.from_file(APP)
    app.run()
    next(b for b in app.button if b.label == "Generate Questions").click()
    app.run()
    assert not app.exception
    return app


# --------------------------------------------------------------------------
# The guard
# --------------------------------------------------------------------------

def test_an_answer_is_submitted_once_however_often_the_page_reruns(practice):
    """The regression this interface exists to avoid.

    Four further re-runs after the submit. Each one re-executes the whole
    script, including the branch that rendered the submit button.
    """
    calls = []

    def submit(question, answer, store, **kwargs):
        calls.append(answer)
        return outcome()

    practice.setattr(session, "submit", submit)
    app = generate(practice, [short_answer()])

    app.text_area[0].set_value("No handshake is performed.").run()
    next(b for b in app.button if b.label == "Submit answer").click().run()
    assert len(calls) == 1, "one submission"

    for _ in range(4):
        app.run()
    assert len(calls) == 1, "a re-run must re-display the mark, not re-submit it"
    assert any("handshake but not retransmission" in m.value for m in app.markdown)


def test_the_submit_button_is_gone_once_the_question_is_answered(practice):
    """Removing the control is what makes a second write unreachable by hand."""
    practice.setattr(session, "submit", lambda *a, **k: outcome())
    app = generate(practice, [short_answer()])

    assert any(b.label == "Submit answer" for b in app.button)
    app.text_area(key="text_1_1").set_value("No handshake.").run()
    app.button(key="submit_1_1").click().run()
    # The click and the re-render happen in the same run, so the button is
    # still in that run's output. The run after it is the one that matters.
    app.run()
    assert not any(b.label == "Submit answer" for b in app.button)
    assert app.text_area(key="text_1_1").disabled


def test_each_question_is_submitted_independently(practice):
    """Answering Q1 must not mark Q2, and must not block it either."""
    calls = []
    practice.setattr(session, "submit",
                     lambda q, a, s, **k: (calls.append(a), outcome())[1])
    app = generate(practice, [short_answer(), short_answer(question="And TCP?")])

    assert app.text_area.len == 2
    app.text_area(key="text_1_1").set_value("First.").run()
    app.button(key="submit_1_1").click().run()
    app.run()
    assert calls == ["First."]

    remaining = [b for b in app.button if b.label == "Submit answer"]
    assert len(remaining) == 1, "the unanswered question keeps its button"
    assert remaining[0].key == "submit_1_2"

    app.text_area(key="text_1_2").set_value("Second.").run()
    app.button(key="submit_1_2").click().run()
    assert calls == ["First.", "Second."]


# --------------------------------------------------------------------------
# What the student is shown
# --------------------------------------------------------------------------

def test_a_mark_that_was_not_saved_says_so_without_hiding_the_mark(practice):
    """Two model calls already succeeded; the student keeps their feedback."""
    practice.setattr(session, "submit", lambda *a, **k: outcome(
        recorded=False, record_error="the attempts directory is not writable"))
    app = generate(practice, [short_answer()])

    app.text_area[0].set_value("No handshake.").run()
    next(b for b in app.button if b.label == "Submit answer").click().run()

    assert any("handshake but not retransmission" in m.value for m in app.markdown)
    assert any("not saved to your history" in w.value for w in app.warning)


def test_an_unexplained_mark_says_the_explanation_is_missing(practice):
    practice.setattr(session, "submit", lambda *a, **k: outcome(
        feedback=None, cited_pages=[], feedback_error="quota exhausted"))
    app = generate(practice, [short_answer()])

    app.text_area[0].set_value("No handshake.").run()
    next(b for b in app.button if b.label == "Submit answer").click().run()
    assert any("explanation could not be generated" in c.value for c in app.caption)


def test_an_ungraded_answer_shows_the_reason_rather_than_a_zero(practice):
    practice.setattr(session, "submit", lambda *a, **k: outcome(
        graded=False, score=0, reason="No answer was submitted.", feedback=None))
    app = generate(practice, [short_answer()])

    app.text_area[0].set_value("   ").run()
    next(b for b in app.button if b.label == "Submit answer").click().run()
    assert any("No answer was submitted." in i.value for i in app.info)


def test_a_failure_while_marking_is_shown_and_leaves_the_question_answerable(practice):
    """A provider failure is not a wrong answer, so the attempt is not spent."""
    from config import StudyForgeError

    def boom(*args, **kwargs):
        raise StudyForgeError("Marking this answer failed. quota exhausted")

    practice.setattr(session, "submit", boom)
    app = generate(practice, [short_answer()])

    app.text_area[0].set_value("No handshake.").run()
    next(b for b in app.button if b.label == "Submit answer").click().run()

    assert any("quota exhausted" in e.value for e in app.error)
    assert any(b.label == "Submit answer" for b in app.button), "retry stays available"


# --------------------------------------------------------------------------
# The grounding gate reaches short answers too
# --------------------------------------------------------------------------

def test_an_ungrounded_question_cannot_be_answered_at_all(practice):
    """Previously only multiple-choice checking was withheld on these."""
    def must_not_run(*args, **kwargs):
        raise AssertionError("an ungrounded question was submitted")

    practice.setattr(session, "submit", must_not_run)
    app = generate(practice, [short_answer(
        grounded=False, grounding_warning="Ungrounded: evidence missing.")])

    assert app.text_area.len == 0, "no answer box on a question that is not marked"
    assert not any(b.label == "Submit answer" for b in app.button)
    assert any("Ungrounded: evidence missing." in w.value for w in app.warning)


# --------------------------------------------------------------------------
# Progress
# --------------------------------------------------------------------------

def test_the_progress_view_renders_the_history(practice):
    practice.setattr(session, "progress", lambda *a, **k: {
        "summary": {"total": 3, "graded": 2, "ungraded": 1, "score": 7,
                    "max_score": 10, "accuracy": 0.7, "sessions": 2,
                    "first_practised": "2026-12-01T09:00:00.000000Z",
                    "last_practised": "2026-12-05T09:00:00.000000Z"},
        "topics": [{"topic": "Routing", "attempts": 2, "score": 7, "max_score": 10,
                    "accuracy": 0.7, "standing": "practising", "trend": "improving",
                    "last_seen": "2026-12-05T09:00:00.000000Z"}],
        "sessions": [{"date": "2026-12-05", "total": 1, "graded": 1, "ungraded": 0,
                      "score": 4, "max_score": 5, "accuracy": 0.8,
                      "attempts": [{"question": "Why is UDP connectionless?",
                                    "score": 4, "max_score": 5, "graded": True}]}]})
    app = generate(practice, [short_answer()])

    assert any("Routing" in m.value for m in app.markdown)
    assert any("70%" in m.value for m in app.markdown)
    assert any("1 answer(s) were not marked" in c.value for c in app.caption)


def test_an_empty_history_is_not_an_error(practice):
    """A student who has not practised yet is told so, not shown a failure."""
    app = generate(practice, [short_answer()])
    assert not app.exception
    assert any("have not answered anything yet" in i.value for i in app.info)
