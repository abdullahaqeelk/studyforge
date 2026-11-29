"""
Performance-record fixtures for SF-19 and SF-20 (docs/performance-contract.md).

SF-19 (adaptive topic selection) and SF-20 (session history) are written against
these rather than against SF-18 itself, so all three proceed in parallel.
Nothing here touches the filesystem or calls a model.

When SF-18 merges these fixtures stay: they are what lets the SF-19 and SF-20
suites run on a clean clone, and they are the executable statement of the
contract. If SF-18 stops producing something that matches, the contract changed
and docs/performance-contract.md changes with it.
"""

from __future__ import annotations

DOCUMENT_ID = "a3f9c21b8d4e6072"
MAX_SCORE = 5


def _attempt(attempt_id, topics, score, *, timestamp, question="Q?",
             question_type="short_answer", source_page=4, graded=True,
             reason=None, document_id=DOCUMENT_ID) -> dict:
    return {
        "attempt_id": attempt_id,
        "document_id": document_id,
        "timestamp": timestamp,
        "question": question,
        "question_type": question_type,
        "source_page": source_page,
        "topics": list(topics),
        "graded": graded,
        "reason": reason,
        "score": score,
        "max_score": MAX_SCORE,
    }


# ---------------------------------------------------------------------------
# Individual attempts
# ---------------------------------------------------------------------------

def graded_attempt() -> dict:
    """A marked free-text answer covering two topics — the ordinary case."""
    return _attempt("a1", ["Interpolation", "Operators"], 3,
                    timestamp="2026-11-27T09:15:00Z",
                    question="What does the backward difference operator compute?")


def full_marks_attempt() -> dict:
    return _attempt("a2", ["Interpolation"], 5, timestamp="2026-11-27T09:20:00Z")


def zero_marks_attempt() -> dict:
    """Graded and wrong. Counts against the topic, unlike an ungraded attempt."""
    return _attempt("a3", ["Operators"], 0, timestamp="2026-11-28T14:02:00Z")


def multiple_choice_attempt() -> dict:
    """Correct MCQ. Scores 1/1, not 5/5 — rule 2.

    Topics come from the question's source_evidence, not from every chunk on
    source_page: a page holding Routing and Congestion Control must not credit
    both for a question only one of them supports.
    """
    return dict(_attempt("a4", ["Routing"], 1, timestamp="2026-11-28T14:05:00Z",
                         question_type="multiple_choice", source_page=7),
                max_score=1)


def ungraded_attempt() -> dict:
    """Ungraded and untagged — the question itself was never grounded.

    Reaches step 3 of the resolution order: the grading result has no evidence
    (retrieval found nothing) and the question has no source_evidence either,
    so there is nothing to attribute. Contrast blank_answer_attempt(), which is
    equally ungraded but whose question was grounded.
    """
    return _attempt("a5", [], 0, timestamp="2026-11-28T14:10:00Z",
                    graded=False,
                    reason="No passage on page 4 cleared the similarity floor.")


def blank_answer_attempt() -> dict:
    """Ungraded but tagged — the case that makes rule 3 testable.

    The submission was blank, so SF-15 returns graded=False without a model
    call, but the question itself was well grounded and its evidence chunks are
    known. Topics are therefore populated even though the attempt is ungraded:
    the writer does not clear them, and `graded` is the only filter the
    aggregate applies.

    Raised by @coder-og in review of PR #16. Without this record, dropping the
    `graded` filter from topic_performance() produces an identical aggregate
    and the test proves nothing.
    """
    return _attempt("a8", ["Interpolation"], 0, timestamp="2026-11-29T09:00:00Z",
                    graded=False, reason="No answer was submitted.")


def untagged_attempt() -> dict:
    """Graded, but its chunks carried no labels. Contributes to no topic."""
    return _attempt("a6", [], 4, timestamp="2026-11-29T08:00:00Z")


def other_document_attempt() -> dict:
    """Used to check that document_id filtering works."""
    return _attempt("a7", ["Interpolation"], 1, timestamp="2026-11-29T08:30:00Z",
                    document_id="ffffffffffffffff")


def history() -> list[dict]:
    """A full attempt list, oldest first, as stored."""
    return [graded_attempt(), full_marks_attempt(), zero_marks_attempt(),
            multiple_choice_attempt(), ungraded_attempt(), untagged_attempt(),
            other_document_attempt(), blank_answer_attempt()]


# ---------------------------------------------------------------------------
# The aggregate SF-19 reads
# ---------------------------------------------------------------------------

def topic_performance() -> dict:
    """What topic_performance(DOCUMENT_ID) returns for history() above.

    Worked through so the arithmetic is checkable by hand:

      Interpolation   a1 (3/5) + a2 (5/5)            = 8/10  -> 0.8
      Operators       a1 (3/5) + a3 (0/5)            = 3/10  -> 0.3
      Routing         a4 (1/1)                       = 1/1   -> 1.0

    a1 counts once for each of its two topics (rule 5), so the per-topic totals
    do not sum to the student's overall score. a4 is multiple choice and scores
    out of 1, not 5 (rule 2).

    Three records are excluded, each for a different reason, so a bug in any one
    filter changes this result: a5 is ungraded and untagged, a8 is ungraded but
    tagged Interpolation, and a7 belongs to another document. a6 is graded but
    carries no topics, so it contributes to nothing while still counting as
    practice in attempt_history().
    """
    return {
        "Interpolation": {"attempts": 2, "score": 8, "max_score": 10,
                          "accuracy": 0.8, "last_seen": "2026-11-27T09:20:00Z"},
        "Operators": {"attempts": 2, "score": 3, "max_score": 10,
                      "accuracy": 0.3, "last_seen": "2026-11-28T14:02:00Z"},
        "Routing": {"attempts": 1, "score": 1, "max_score": 1,
                    "accuracy": 1.0, "last_seen": "2026-11-28T14:05:00Z"},
    }


def empty_performance() -> dict:
    """A student who has practised nothing. Not an error (rule 6)."""
    return {}


def single_weak_topic() -> dict:
    """The shape SF-19's selection logic should act on most strongly."""
    return {
        "Interpolation": {"attempts": 4, "score": 18, "max_score": 20,
                          "accuracy": 0.9, "last_seen": "2026-11-29T10:00:00Z"},
        "Operators": {"attempts": 3, "score": 2, "max_score": 15,
                      "accuracy": 0.133, "last_seen": "2026-11-29T10:05:00Z"},
    }


def zero_max_score_topic() -> dict:
    """Rule 5: accuracy is 0.0, never undefined. SF-19 sorts on it."""
    return {
        "Operators": {"attempts": 0, "score": 0, "max_score": 0,
                      "accuracy": 0.0, "last_seen": "2026-11-29T10:05:00Z"},
    }
