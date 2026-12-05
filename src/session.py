"""
StudyForge — the practice session: one document, answered and recorded (SF-21).

SF-14 through SF-20 each solved one stage and each exposes its own entry
point. Composing them is the remaining work, and it does not belong in
`app.py`: Streamlit re-runs its whole script on every widget interaction, so
logic written in the render path runs again on every click. Putting the
composition here instead gives the interface one call per student action, and
gives that composition a place where it can be tested without a browser or a
model.

Three student actions, three functions:

    store = open_document(pdf_path)         # SF-11
    outcome = submit(question, "...", store) # SF-14/15 -> SF-16 -> SF-18
    view = progress(store["document_id"])    # SF-18 -> SF-20

plus `next_topic(store)` for SF-19's adaptive ordering.

Every collaborator is injectable. The defaults are the real modules; the tests
pass stubs, so this module's own ordering and failure handling are checked
without a provider key or a vector store on disk.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path

from agents.answer_grader import grade_answer as _grade_answer
from agents.feedback import generate_feedback as _generate_feedback
from answer_check import evaluate_answer as _evaluate_answer
from config import StudyForgeError
from performance import attempt_history as _attempt_history
from performance import record_attempt as _record_attempt
from performance import topic_performance as _topic_performance
from planner import plan_practice as _plan_practice
from progress import build_progress as _build_progress
from vector_store import get_store as _get_store

LOGGER = logging.getLogger(__name__)


class SessionError(StudyForgeError):
    """A practice session action could not be completed."""


# --------------------------------------------------------------------------
# The document
# --------------------------------------------------------------------------

def open_document(pdf_path: str | Path, get_store: Callable[..., dict] = _get_store) -> dict:
    """Load (or build) the vector store for the document being practised.

    The store is what every later stage needs: SF-15 grades against the chunks
    on the cited page, SF-18 resolves chunk ids to topics, and SF-19 plans from
    the tagged chunks. `document_id` on the returned store is the identity the
    whole history is keyed by.

    The path must still exist when this is called — the identity is a digest of
    the file's bytes, so a store cannot be found again once the upload has been
    deleted. That is why the interface keeps the uploaded PDF for as long as the
    document is the active one, rather than deleting it after generation.

    Args:
        pdf_path: path to the uploaded PDF, on disk.
        get_store: SF-11's `get_store`.

    Returns:
        The document's vector store.

    Raises:
        SessionError: the document could not be read or indexed.
    """
    try:
        return get_store(str(pdf_path))
    except StudyForgeError as exc:
        # Named for the student, not for the module that failed: at this point
        # they have uploaded a file and pressed one button.
        raise SessionError(f"Preparing this document failed. {exc}") from exc


# --------------------------------------------------------------------------
# Submitting an answer
# --------------------------------------------------------------------------

def is_answerable(question: dict) -> bool:
    """Whether a question may be answered at all.

    A question that failed SF-12's grounding check is not served for credit.
    Grading it would mark an answer against a question the source material does
    not support, and recording that mark would then feed SF-19's planner and
    SF-20's progress view a figure with nothing behind it. The existing
    interface already withholds multiple-choice checking on these; SF-21
    applies the same rule to short answers, in one place, for both.

    Grounding must be stated, not merely un-contradicted. The interface
    previously asked whether `grounded` was *False*, which let a question
    carrying no grounding keys at all — a malformed item, or one from a future
    path that forgets to set them — through as though it had passed. SF-12
    always sets `grounded`, so requiring it costs nothing on the real path and
    closes that gap. This is the same reasoning as SF-17's tripwire: a
    generative path that asserts nothing about its grounding is not trusted by
    default.
    """
    if not isinstance(question, dict):
        return False
    if question.get("grounding_warning"):
        return False
    return question.get("grounded") is True


def submit(
    question: dict,
    answer: str | int,
    store: dict,
    *,
    directory: Path | None = None,
    grade_answer: Callable[..., dict] = _grade_answer,
    evaluate_answer: Callable[..., dict] = _evaluate_answer,
    generate_feedback: Callable[..., dict] = _generate_feedback,
    record_attempt: Callable[..., dict] = _record_attempt,
) -> dict:
    """Mark one submitted answer, explain it, and record it — in that order.

    Short answers go to SF-15 and then to SF-16. Multiple-choice answers are
    marked locally by SF-14 and need no explanation: the correct option is
    shown, and spending a model call to restate it would be a call per click.
    Either way the result is recorded by SF-18, which is what makes SF-19 and
    SF-20 work at all — before this, nothing ever wrote to the history.

    Args:
        question: a validated question from SF-12.
        answer: the student's text, or the index of the chosen option.
        store: the document's store, from `open_document`.
        directory: where attempts are written. Defaults to SF-18's location.
        grade_answer, evaluate_answer, generate_feedback, record_attempt:
            the collaborating stages, injectable for testing.

    Returns:
        One shape for both question types, so the interface renders it with one
        branch rather than two:

            graded        bool    whether a mark was awarded
            score         int
            max_score     int     5 for a short answer, 1 for a choice
            reason        str|None why an answer was not graded
            feedback      str|None SF-16's explanation; None for a choice
            cited_pages   list     the pages the explanation drew on
            covered       list     rubric points credited (short answer)
            missed        list     rubric points not credited (short answer)
            is_correct    bool|None  the choice verdict; None for a short answer
            correct_option int|None   the right index, for showing it
            recorded      bool    whether the attempt reached the history
            record_error  str|None why it did not

    Raises:
        SessionError: the question is not answerable, or a stage failed. A
            failure to *record* is reported in the result rather than raised —
            see below.
    """
    if not isinstance(store, dict) or not store.get("document_id"):
        raise SessionError("A prepared document is required before answering.")
    if not is_answerable(question):
        raise SessionError(
            "This question failed its source-grounding check, so it is not "
            "marked. Generate a new set of questions.")

    question_type = question.get("question_type")
    if question_type == "multiple_choice":
        outcome = _submit_choice(question, answer, evaluate_answer)
    elif question_type == "short_answer":
        outcome = _submit_text(question, answer, store, grade_answer, generate_feedback)
    else:
        raise SessionError(f"Unknown question type {question_type!r}.")

    # Recording is deliberately the last step, and deliberately not fatal.
    #
    # The mark and the explanation already exist by this point, and for a short
    # answer they cost two model calls. Raising here would throw both away and
    # show the student an error in place of work that succeeded, to report a
    # problem with a local file write. So the outcome is returned and the
    # failure is carried on it: the student sees their feedback, the interface
    # can say the attempt was not saved, and the history is short one row
    # rather than the session being lost. The reverse trade — losing the
    # feedback to protect the history — would be the wrong way round, because
    # the history exists to serve the student, not the other way about.
    try:
        attempt = record_attempt(outcome["_result"], question, store, directory)
    except StudyForgeError as exc:
        LOGGER.warning("SF-21 attempt_not_recorded page=%s error=%s",
                       question.get("source_page"), exc)
        outcome = {**outcome, "recorded": False, "record_error": str(exc)}
    else:
        outcome = {**outcome, "recorded": True, "record_error": None,
                   "attempt_id": attempt.get("attempt_id")}

    return {key: value for key, value in outcome.items() if key != "_result"}


def _submit_choice(question: dict, answer: object,
                   evaluate_answer: Callable[..., dict]) -> dict:
    """Mark a multiple-choice answer locally (SF-14). No model call."""
    if type(answer) is not int:
        raise SessionError("Choose an option before submitting.")
    try:
        verdict = evaluate_answer(question, answer)
    except StudyForgeError as exc:
        raise SessionError(f"Marking this answer failed. {exc}") from exc

    # Contract rule: a choice scores 1/1, not 5/5 — a four-option question and
    # a five-point rubric are not the same amount of evidence about a topic.
    score = 1 if verdict["is_correct"] else 0
    return {
        "graded": True, "score": score, "max_score": 1, "reason": None,
        "feedback": None, "cited_pages": [], "covered": [], "missed": [],
        "is_correct": verdict["is_correct"],
        "correct_option": verdict["correct_option"],
        "_result": verdict,
    }


def _submit_text(question: dict, answer: object, store: dict,
                 grade_answer: Callable[..., dict],
                 generate_feedback: Callable[..., dict]) -> dict:
    """Grade a short answer (SF-15) and explain it (SF-16)."""
    if not isinstance(answer, str):
        raise SessionError("Write an answer before submitting.")

    try:
        result = grade_answer(question["question"], answer,
                              question["source_page"], store)
    except StudyForgeError as exc:
        raise SessionError(f"Marking this answer failed. {exc}") from exc

    # SF-16 returns an ungraded result unexplained rather than inventing an
    # explanation, so there is no need to branch on 'graded' here. It is still
    # worth not spending the call: a blank submission or an empty retrieval has
    # nothing to explain and 'reason' already says so.
    if result["graded"]:
        try:
            result = generate_feedback(result)
        except StudyForgeError as exc:
            # The mark stands on its own. Feedback is an addition to it, and
            # losing the addition must not lose the mark.
            LOGGER.warning("SF-21 feedback_unavailable page=%s error=%s",
                           question.get("source_page"), exc)
            result = {**result, "feedback": None, "cited_pages": [],
                      "feedback_error": str(exc)}

    return {
        "graded": result["graded"], "score": result["score"],
        "max_score": result["max_score"], "reason": result["reason"],
        "feedback": result.get("feedback"),
        "cited_pages": result.get("cited_pages") or [],
        "covered": result.get("covered") or [],
        "missed": result.get("missed") or [],
        "feedback_error": result.get("feedback_error"),
        "is_correct": None, "correct_option": None,
        "_result": result,
    }


# --------------------------------------------------------------------------
# What to practise next, and how it is going
# --------------------------------------------------------------------------

def next_topic(
    store: dict,
    plan_practice: Callable[..., tuple] = _plan_practice,
    topic_performance: Callable[..., dict] = _topic_performance,
) -> tuple[str | None, list[dict]]:
    """SF-19's choice of topic for this document, with its source chunks.

    Returns (None, []) when the document has no tagged topics — a document that
    cannot be planned over is not an error, it just has nothing to order.

    Raises:
        SessionError: the stored history could not be read.
    """
    try:
        return plan_practice(store, topic_performance)
    except StudyForgeError as exc:
        raise SessionError(f"Planning the next topic failed. {exc}") from exc


def progress(
    document_id: str | None = None,
    *,
    directory: Path | None = None,
    read_history: Callable[..., list[dict]] = _attempt_history,
    build_progress: Callable[..., dict] = _build_progress,
) -> dict:
    """SF-20's progress view for one document, or for everything practised.

    SF-20 reads the history exactly once and derives every figure from that one
    snapshot, so the summary and the topic rows cannot disagree. This wrapper
    exists to bind the directory without turning that one read into two.

    Raises:
        SessionError: the history could not be read or is unusable.
    """
    def reader(doc_id: str | None = None) -> list[dict]:
        return read_history(doc_id, directory=directory)

    try:
        return build_progress(reader, document_id)
    except StudyForgeError as exc:
        raise SessionError(f"Reading your progress failed. {exc}") from exc
