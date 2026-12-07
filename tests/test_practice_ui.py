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


# --------------------------------------------------------------------------
# Indexing belongs to the actions that need chunks (review of 2b49a08)
# --------------------------------------------------------------------------

def test_uploading_alone_does_not_index_the_document(practice):
    """Streamlit renders every tab on every run, hidden ones included.

    The Progress tab asked the store for the document's identity, so merely
    choosing a file chunked, tagged and embedded it — two provider calls the
    student never asked for — and a provider outage then broke the progress
    view even though reading a stored history needs no provider.
    """
    calls = []
    practice.setattr(session, "open_document",
                     lambda path: (calls.append(path), STORE)[1])

    app = AppTest.from_file(APP)
    app.run()

    assert not app.exception
    assert calls == [], "an upload on its own must not reach the indexer"


def test_the_progress_tab_reads_a_history_while_indexing_is_unavailable(practice):
    """A provider outage must not hide work the student has already done."""
    from config import StudyForgeError

    def unavailable(path):
        raise StudyForgeError("Preparing this document failed. quota exhausted")

    practice.setattr(session, "open_document", unavailable)
    practice.setattr(session, "progress", lambda *a, **k: {
        "summary": {"total": 2, "graded": 2, "ungraded": 0, "score": 7,
                    "max_score": 10, "accuracy": 0.7, "sessions": 1,
                    "first_practised": "2026-12-01T09:00:00.000000Z",
                    "last_practised": "2026-12-05T09:00:00.000000Z"},
        "topics": [], "sessions": []})

    app = AppTest.from_file(APP)
    app.run()

    assert not app.exception
    assert not app.error, "nothing has failed yet; the student only chose a file"


def test_generating_questions_does_index(practice):
    """The contained half of the rule: an action that needs chunks gets them."""
    calls = []
    practice.setattr(session, "open_document",
                     lambda path: (calls.append(path), STORE)[1])
    practice.setattr(session, "submit", lambda *a, **k: outcome())
    app = generate(practice, [short_answer()])

    app.text_area(key="text_1_1").set_value("No handshake.").run()
    app.button(key="submit_1_1").click().run()
    assert len(calls) == 1, "submitting an answer needs the store"


def test_identify_topics_and_the_planner_read_the_same_labels(practice):
    """Two taggings of one document can disagree; the store is the one source.

    Identify Topics re-extracted and re-tagged the PDF through
    topics_for_pdf(), independently of the labels SF-18 put on the indexed
    chunks — so the list could contradict the topic SF-19 recommends.
    """
    store = {"document_id": "a3f9c21b8d4e6072",
             "chunks": [{"page": 1, "text": "...", "topics": ["Routing"]},
                        {"page": 2, "text": "...", "topics": ["Operators"]}]}
    practice.setattr(session, "open_document", lambda path: store)
    practice.setattr(session, "next_topic", lambda s: ("Routing", s["chunks"][:1]))

    import topics as topics_module
    practice.setattr(topics_module, "topics_for_pdf", lambda path: (_ for _ in ()).throw(
        AssertionError("the PDF was tagged a second time")))

    app = AppTest.from_file(APP)
    app.run()
    next(b for b in app.button if b.label == "Identify Topics").click().run()
    listed = [m.value for m in app.markdown if "`" in m.value]

    next(b for b in app.button if b.label == "Suggest what to practise").click().run()
    suggested = [i.value for i in app.info if "Practise next" in i.value]

    assert any("Routing" in value for value in listed), "listed from the store"
    assert suggested and "Routing" in suggested[0]
    assert any("Operators" in value for value in listed)


# --------------------------------------------------------------------------
# The planner's recommendation describes itself honestly
# --------------------------------------------------------------------------

def test_the_recommendation_does_not_claim_the_topic_is_the_weakest(practice):
    """SF-19 ranks unpractised topics ahead of measured weak ones.

    Found in the manual test: the progress table read "Diagonal Dominance —
    17% — Needs work" while Suggest returned Eigenvalues and Eigenvectors,
    which had never been attempted. The planner was right; the label called
    its answer the student's weakest topic, which the system had not measured
    and which contradicted the table beside it.
    """
    practice.setattr(session, "next_topic",
                     lambda s: ("Eigenvalues and Eigenvectors", [{"page": 2}] * 10))
    app = generate(practice, [short_answer()])
    next(b for b in app.button if b.label == "Suggest what to practise").click().run()

    line = next(i.value for i in app.info if "Eigenvalues and Eigenvectors" in i.value)
    assert "weakest" not in line.lower(), "the system has not measured this topic"
    assert "Practise next" in line
    assert "10 source passage(s)" in line
    assert "not been tested on" in line, "say why an unpractised topic comes first"


def test_the_progress_caption_does_not_equate_its_order_with_the_planners(practice):
    """The table holds measured topics only; SF-19 orders a different set."""
    practice.setattr(session, "progress", lambda *a, **k: {
        "summary": {"total": 2, "graded": 2, "ungraded": 0, "score": 1,
                    "max_score": 6, "accuracy": 0.17, "sessions": 1,
                    "first_practised": "2026-12-05T20:04:00.000000Z",
                    "last_practised": "2026-12-05T20:04:00.000000Z"},
        "topics": [{"topic": "Diagonal Dominance", "attempts": 2, "score": 1,
                    "max_score": 6, "accuracy": 0.17, "standing": "struggling",
                    "trend": "unknown", "last_seen": "2026-12-05T20:04:00.000000Z"}],
        "sessions": []})
    app = generate(practice, [short_answer()])
    captions = [c.value for c in app.caption]
    order_caption = next(c for c in captions if "weakest first" in c.lower())

    assert "the order SF-19 serves practice in" not in order_caption
    assert "Measured topics" in order_caption
    assert "do not appear here" in order_caption
