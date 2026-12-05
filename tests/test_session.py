"""
Unit tests for src/session.py (SF-21).

Every collaborator is injected, so the ordering and the failure handling are
checked without a provider key, a store on disk or a browser. What is under
test here is the composition itself: that the stages run in the right order,
that a failure in one of them costs the student as little as possible, and
that nothing is recorded twice or recorded when it should not be.
"""

import pytest

from answer_check import AnswerCheckError
from config import StudyForgeError
from performance import PerformanceError
from session import SessionError, is_answerable, next_topic, open_document, progress, submit

STORE = {"document_id": "a3f9c21b8d4e6072", "chunks": [{"page": 3, "topics": ["Routing"]}]}


def short_answer(**over):
    return {"question": "Why is UDP connectionless?", "question_type": "short_answer",
            "source_page": 3, "grounded": True, "grounding_warning": None,
            "source_evidence": [{"page": 3, "chunk_id": 4, "quote": "UDP sends without a handshake."}],
            **over}


def choice(**over):
    return {"question": "Which protocol is connectionless?",
            "question_type": "multiple_choice", "source_page": 3,
            "options": ["TCP", "UDP", "SCTP", "QUIC"], "correct_option": 1,
            "grounded": True, "grounding_warning": None, "source_evidence": [],
            **over}


def graded(score=4, **over):
    return {"question": "Why is UDP connectionless?", "answer": "No handshake.",
            "source_page": 3, "graded": True, "reason": None,
            "score": score, "max_score": 5,
            "covered": [{"point": "No handshake", "page": 3, "chunk_id": 4}],
            "missed": [{"point": "No retransmission", "page": 3, "chunk_id": 5}],
            **over}


def recorder(log):
    def record(result, question, store, directory=None):
        log.append((question["question"], result.get("score"), directory))
        return {"attempt_id": f"attempt-{len(log)}"}
    return record


# --------------------------------------------------------------------------
# open_document
# --------------------------------------------------------------------------

def test_open_document_returns_the_store():
    assert open_document("/tmp/lecture.pdf", get_store=lambda path: STORE) is STORE


def test_open_document_names_the_student_facing_failure():
    def boom(path):
        raise StudyForgeError("the file is not a PDF")

    with pytest.raises(SessionError, match="Preparing this document failed"):
        open_document("/tmp/lecture.pdf", get_store=boom)


# --------------------------------------------------------------------------
# Grounding gate
# --------------------------------------------------------------------------

@pytest.mark.parametrize("question, answerable", [
    (short_answer(), True),
    (short_answer(grounded=False), False),
    (short_answer(grounding_warning="Ungrounded: evidence missing."), False),
    (choice(), True),
    (choice(grounded=False), False),
    ({}, False),
])
def test_only_grounded_questions_are_answerable(question, answerable):
    assert is_answerable(question) is answerable


def test_an_ungrounded_question_is_neither_graded_nor_recorded():
    """A mark here would reach SF-19 and SF-20 with nothing behind it."""
    log = []

    def must_not_run(*args, **kwargs):
        raise AssertionError("an ungrounded question reached a later stage")

    with pytest.raises(SessionError, match="source-grounding check"):
        submit(short_answer(grounded=False), "No handshake.", STORE,
               grade_answer=must_not_run, record_attempt=recorder(log))
    assert log == [], "nothing may be written for a question that is not served"


# --------------------------------------------------------------------------
# Short answers: grade -> explain -> record
# --------------------------------------------------------------------------

def test_a_short_answer_is_graded_then_explained_then_recorded():
    order = []

    def grade(question, answer, page, store):
        order.append("grade")
        return graded()

    def explain(result):
        order.append("explain")
        return {**result, "feedback": "You covered the handshake.", "cited_pages": [3]}

    def record(result, question, store, directory=None):
        order.append("record")
        return {"attempt_id": "a1"}

    outcome = submit(short_answer(), "No handshake.", STORE,
                     grade_answer=grade, generate_feedback=explain, record_attempt=record)

    assert order == ["grade", "explain", "record"], "feedback must exist before it is stored"
    assert (outcome["graded"], outcome["score"], outcome["max_score"]) == (True, 4, 5)
    assert outcome["feedback"] == "You covered the handshake."
    assert outcome["cited_pages"] == [3]
    assert outcome["recorded"] is True and outcome["record_error"] is None
    assert len(outcome["covered"]) == 1 and len(outcome["missed"]) == 1


def test_an_ungraded_answer_costs_no_feedback_call_but_is_still_recorded():
    """Rule 3: an ungraded attempt stays in the history and out of the aggregate."""
    log = []

    def explain(result):
        raise AssertionError("there is no grade to explain")

    outcome = submit(
        short_answer(), "", STORE,
        grade_answer=lambda *a: graded(score=0, graded=False,
                                       reason="No answer was submitted.",
                                       covered=[], missed=[]),
        generate_feedback=explain, record_attempt=recorder(log))

    assert outcome["graded"] is False
    assert outcome["reason"] == "No answer was submitted."
    assert outcome["feedback"] is None
    assert outcome["recorded"] is True, "the attempt is part of the student's history"
    assert len(log) == 1


def test_losing_the_feedback_does_not_lose_the_mark():
    """SF-16 is an addition to the grade, not a precondition for it."""
    def explain(result):
        raise StudyForgeError("quota exhausted")

    outcome = submit(short_answer(), "No handshake.", STORE,
                     grade_answer=lambda *a: graded(),
                     generate_feedback=explain,
                     record_attempt=lambda *a, **k: {"attempt_id": "a1"})

    assert outcome["score"] == 4, "the mark survives"
    assert outcome["feedback"] is None
    assert "quota exhausted" in outcome["feedback_error"]
    assert outcome["recorded"] is True


def test_a_grading_failure_is_raised_not_recorded_as_a_zero():
    """A provider failure is not a wrong answer and must never be stored as one."""
    log = []

    def grade(*args):
        raise StudyForgeError("quota exhausted")

    with pytest.raises(SessionError, match="Marking this answer failed"):
        submit(short_answer(), "No handshake.", STORE,
               grade_answer=grade, record_attempt=recorder(log))
    assert log == []


def test_a_non_string_answer_is_refused_before_any_model_call():
    def must_not_run(*args, **kwargs):
        raise AssertionError("a model call was spent on an unusable submission")

    with pytest.raises(SessionError, match="Write an answer"):
        submit(short_answer(), 2, STORE, grade_answer=must_not_run)


# --------------------------------------------------------------------------
# Multiple choice: marked locally, recorded, never explained
# --------------------------------------------------------------------------

@pytest.mark.parametrize("chosen, correct, score", [(1, True, 1), (0, False, 0)])
def test_a_choice_is_marked_locally_and_scores_one_point(chosen, correct, score):
    log = []
    outcome = submit(choice(), chosen, STORE, record_attempt=recorder(log))

    assert outcome["is_correct"] is correct
    assert (outcome["score"], outcome["max_score"]) == (score, 1), "a choice is 1/1, not 5/5"
    assert outcome["correct_option"] == 1, "the right option is shown either way"
    assert outcome["recorded"] is True and len(log) == 1


def test_a_choice_spends_no_feedback_call():
    """One call per click is the cost this avoids; the answer is already shown."""
    def explain(result):
        raise AssertionError("a model call was spent restating the correct option")

    submit(choice(), 1, STORE, generate_feedback=explain,
           record_attempt=lambda *a, **k: {"attempt_id": "a1"})


def test_an_unchosen_option_is_refused():
    with pytest.raises(SessionError, match="Choose an option"):
        submit(choice(), None, STORE, record_attempt=recorder([]))


def test_an_unknown_question_type_is_refused():
    with pytest.raises(SessionError, match="Unknown question type"):
        submit(short_answer(question_type="essay"), "text", STORE)


def test_a_marking_error_from_sf14_surfaces_as_a_session_error():
    def boom(question, option):
        raise AnswerCheckError("invalid 'correct_option' index")

    with pytest.raises(SessionError, match="Marking this answer failed"):
        submit(choice(), 1, STORE, evaluate_answer=boom, record_attempt=recorder([]))


# --------------------------------------------------------------------------
# Recording failure: reported, never fatal
# --------------------------------------------------------------------------

def test_a_failed_write_returns_the_grade_with_the_failure_on_it():
    """Two model calls already succeeded. A local write problem must not void them."""
    def boom(result, question, store, directory=None):
        raise PerformanceError("the attempts directory is not writable")

    outcome = submit(short_answer(), "No handshake.", STORE,
                     grade_answer=lambda *a: graded(),
                     generate_feedback=lambda r: {**r, "feedback": "Good.", "cited_pages": [3]},
                     record_attempt=boom)

    assert outcome["score"] == 4 and outcome["feedback"] == "Good."
    assert outcome["recorded"] is False
    assert "not writable" in outcome["record_error"]


def test_the_attempts_directory_is_passed_through():
    log = []
    submit(choice(), 1, STORE, directory="/tmp/attempts", record_attempt=recorder(log))
    assert log[0][2] == "/tmp/attempts"


def test_a_store_without_an_identity_is_refused():
    """Without a document_id the attempt cannot be keyed, so nothing is marked."""
    with pytest.raises(SessionError, match="prepared document is required"):
        submit(choice(), 1, {"chunks": []}, record_attempt=recorder([]))


def test_the_internal_result_is_not_leaked_to_the_interface():
    outcome = submit(choice(), 1, STORE, record_attempt=lambda *a, **k: {"attempt_id": "a1"})
    assert "_result" not in outcome


# --------------------------------------------------------------------------
# Planning and progress
# --------------------------------------------------------------------------

def test_next_topic_passes_the_performance_reader_to_the_planner():
    seen = {}

    def plan(store, read_performance):
        seen["store"] = store
        seen["reader"] = read_performance
        return "Routing", [{"page": 3}]

    topic, chunks = next_topic(STORE, plan_practice=plan,
                               topic_performance=lambda doc_id: {})
    assert (topic, len(chunks)) == ("Routing", 1)
    assert seen["store"] is STORE and callable(seen["reader"])


def test_a_document_with_no_tagged_topics_is_not_an_error():
    assert next_topic(STORE, plan_practice=lambda s, r: (None, [])) == (None, [])


def test_a_planning_failure_is_reported_as_one():
    def boom(store, reader):
        raise StudyForgeError("an attempt could not be read")

    with pytest.raises(SessionError, match="Planning the next topic failed"):
        next_topic(STORE, plan_practice=boom)


def test_progress_reads_the_history_once_with_the_document_and_directory():
    reads = []

    def read_history(document_id=None, directory=None):
        reads.append((document_id, directory))
        return []

    view = progress("a3f9c21b8d4e6072", directory="/tmp/attempts",
                    read_history=read_history)
    assert reads == [("a3f9c21b8d4e6072", "/tmp/attempts")], "one read, not two"
    assert view["summary"]["total"] == 0 and view["topics"] == []


def test_progress_across_every_document_passes_no_identity():
    reads = []

    def read_history(document_id=None, directory=None):
        reads.append(document_id)
        return []

    progress(read_history=read_history)
    assert reads == [None]


def test_a_progress_failure_is_reported_as_one():
    def boom(document_id=None, directory=None):
        raise StudyForgeError("an attempt carries an unusable timestamp")

    with pytest.raises(SessionError, match="Reading your progress failed"):
        progress(read_history=boom)
