"""
StudyForge — topic-level performance tracking (SF-18).

Records what a student got right and wrong against the topics of their own
course material, so SF-19 can decide what to practise next and SF-20 can show
progress over time. The structures and the rules are specified in
docs/performance-contract.md; this module implements them.

Two decisions are worth stating here because they are the ones a reader will
question.

Attempts are stored one file per attempt under .progress/attempts/, not
appended to a shared history. A single file would need read, append, write —
and two submissions completing together both read the same list, so the second
write drops the first student's attempt. Streamlit reruns the script on every
interaction, so that race is ordinary rather than theoretical. With one file
per attempt there is no read-modify-write to serialise.

Aggregates are recomputed on every call rather than maintained. Nothing stores
a running total, so SF-19's view of a topic and SF-20's view of the same topic
cannot drift apart.

Usage:

    from performance import record_attempt, topic_performance

    graded = grade_answer(question["question"], answer, question["source_page"], store)
    record_attempt(graded, question, store)

    topic_performance(store["document_id"])
    # {"Interpolation": {"attempts": 2, "score": 8, "max_score": 10,
    #                    "accuracy": 0.8, "last_seen": "..."}}
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from config import StudyForgeError

PROGRESS_DIRECTORY = Path(__file__).resolve().parent.parent / ".progress" / "attempts"

# Free text is a five-point rubric with partial credit; a multiple-choice
# answer is one bit. Recording an MCQ out of 5 would let a lucky guess outweigh
# a marked written answer in SF-19's ordering. See contract rule 2.
MAX_SCORE_BY_TYPE = {"short_answer": 5, "multiple_choice": 1}


class PerformanceError(StudyForgeError):
    """An attempt could not be recorded, or the stored history could not be read."""


def _now() -> str:
    """ISO-8601 UTC with microseconds.

    Second resolution is not enough: two answers submitted in the same second
    would tie, and the tie-break is a random uuid, so the order SF-20 renders
    and the label SF-19 displays would both be arbitrary. Fractional seconds
    still compare lexicographically, which is all SF-19's max() needs.
    """
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# --------------------------------------------------------------------------
# Resolving topics
# --------------------------------------------------------------------------

def _canonical_timestamp(timestamp: str) -> str:
    """Pad a second-resolution timestamp to microseconds.

    Timestamps were second-resolution before microseconds were introduced, and
    the two forms do not sort together: "...00Z" and "...00.100000Z" differ
    first at 'Z' versus '.', and '.' is the lower codepoint, so the newer
    fractional timestamp sorts *before* the older plain one. That reverses
    attempt_history() and makes max() on last_seen return the older of the
    pair. Padding the older form on read puts both on one scale.
    """
    if timestamp.endswith("Z") and "." not in timestamp:
        return f"{timestamp[:-1]}.000000Z"
    return timestamp


def _evidence_chunk_ids(result: dict, question: dict) -> list[int]:
    """The chunks a mark actually rested on, in the contract's resolution order.

    1. the result's own covered and missed points, when it has them
    2. otherwise the question's source_evidence
    3. otherwise nothing

    Step 2 is not only the multiple-choice path. grade_answer() returns empty
    covered and missed lists for a blank submission, so without it a blank
    answer against a well-grounded question would record no topics at all.
    Step 3 is reached only when SF-12 could not ground the question, and such
    an attempt is deliberately not attributed by page: an unverifiable question
    is the one whose topic should least be guessed.
    """
    ids = []
    for key in ("covered", "missed"):
        for point in result.get(key) or []:
            if isinstance(point, dict) and type(point.get("chunk_id")) is int:
                ids.append(point["chunk_id"])
    if ids:
        return ids
    for reference in question.get("source_evidence") or []:
        if isinstance(reference, dict) and type(reference.get("chunk_id")) is int:
            ids.append(reference["chunk_id"])
    return ids


def _topics_for(result: dict, question: dict, store: dict) -> list[str]:
    """Distinct topic labels carried by the evidence chunks, in first-seen order."""
    wanted = set(_evidence_chunk_ids(result, question))
    if not wanted:
        return []
    if not isinstance(store, dict) or not isinstance(store.get("chunks"), list):
        raise PerformanceError("The store holds no chunks to resolve topics against.")

    seen, ordered = set(), []
    for chunk in store["chunks"]:
        if not isinstance(chunk, dict) or chunk.get("chunk_id") not in wanted:
            continue
        labels = chunk.get("topics")
        if not isinstance(labels, list):
            continue
        for label in labels:
            if isinstance(label, str) and label.strip():
                key = label.casefold()
                if key not in seen:
                    seen.add(key)
                    ordered.append(label)
    return ordered


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

def _score_of(result: dict, question_type: str) -> tuple[int, int]:
    """Normalise SF-14's boolean and SF-15's rubric onto one scale."""
    max_score = MAX_SCORE_BY_TYPE[question_type]
    if question_type == "multiple_choice":
        if type(result.get("is_correct")) is not bool:
            raise PerformanceError("A multiple-choice result needs a boolean 'is_correct'.")
        return int(result["is_correct"]), max_score

    score = result.get("score")
    if type(score) is not int or not 0 <= score <= max_score:
        raise PerformanceError(
            f"A graded answer needs an integer score between 0 and {max_score}.")
    return score, max_score


def record_attempt(result: dict, question: dict, store: dict,
                   directory: Path | None = None) -> dict:
    """Store one submitted answer against the topics its mark rested on.

    Args:
        result: a grading result from SF-15, or an evaluation result from SF-14.
        question: the validated question the answer was given to. SF-14's
            result carries no question text, type or evidence, so the question
            supplies all three.
        store: the document's store, for resolving chunk ids to topics.
        directory: where to write. Defaults to .progress/attempts/.

    Returns:
        The stored attempt.

    Raises:
        PerformanceError: the inputs do not meet the contract, or the attempt
            could not be written.
    """
    if not isinstance(result, dict) or not isinstance(question, dict):
        raise PerformanceError("Provide a result and the question it answered.")

    text = question.get("question")
    if not isinstance(text, str) or not text.strip():
        raise PerformanceError("The question must carry its text.")

    question_type = question.get("question_type", "short_answer")
    if question_type not in MAX_SCORE_BY_TYPE:
        raise PerformanceError(f"Unknown question_type {question_type!r}.")

    source_page = question.get("source_page")
    if type(source_page) is not int or source_page < 1:
        raise PerformanceError("The question needs a positive source_page.")

    document_id = store.get("document_id") if isinstance(store, dict) else None
    if not isinstance(document_id, str) or not document_id:
        raise PerformanceError("The store must carry its document_id.")

    # An evaluation result from SF-14 has no "graded" key: a marked
    # multiple-choice answer is graded by definition.
    graded = result["graded"] if "graded" in result else True
    if type(graded) is not bool:
        raise PerformanceError("'graded' must be a boolean.")

    if graded:
        score, max_score = _score_of(result, question_type)
        reason = None
    else:
        # Contract rule 3. Not a wrong answer — the absence of a mark. Scoring
        # a retrieval failure as zero would teach SF-19 that the student is
        # weak at a topic the system failed to retrieve.
        score, max_score = 0, MAX_SCORE_BY_TYPE[question_type]
        reason = result.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise PerformanceError("An ungraded result must say why, in 'reason'.")

    attempt = {
        "attempt_id": uuid.uuid4().hex,
        "document_id": document_id,
        "timestamp": _now(),
        "question": text,
        "question_type": question_type,
        "source_page": source_page,
        # Topics and 'graded' are independent: a blank submission against a
        # well-grounded question has known evidence, so its topics are known.
        "topics": _topics_for(result, question, store),
        "graded": graded,
        "reason": reason,
        "score": score,
        "max_score": max_score,
    }

    target = (directory or PROGRESS_DIRECTORY)
    try:
        target.mkdir(parents=True, exist_ok=True)
        # Written to a temporary file in the same directory and moved into
        # place, as build_store() does: a crash mid-write leaves a stray
        # temporary file rather than a half-written attempt.
        # Suffix deliberately not .json: the reader globs *.json, and pathlib's
        # glob matches dotfiles, so a ".tmp-*.json" staging file would be read
        # as an attempt and a crash would leave one behind permanently.
        handle, temporary = tempfile.mkstemp(dir=target, prefix=".tmp-", suffix=".part")
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(attempt, stream)
        os.replace(temporary, target / f"{attempt['attempt_id']}.json")
    except OSError as exc:
        raise PerformanceError(f"Could not record the attempt: {exc}") from exc
    return attempt


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

def _load_attempts(directory: Path | None = None) -> list[dict]:
    """Every stored attempt, oldest first.

    A file that cannot be parsed raises rather than being skipped. A silently
    dropped attempt is a wrong aggregate, and a wrong aggregate sends the
    student to practise the wrong topic.
    """
    target = directory or PROGRESS_DIRECTORY
    if not target.is_dir():
        return []
    attempts = []
    for path in sorted(target.glob("*.json")):
        # A committed attempt is "<uuid>.json". Anything hidden is a staging
        # file from an interrupted write, not a record.
        if path.name.startswith("."):
            continue
        try:
            attempt = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PerformanceError(f"Could not read attempt '{path.name}': {exc}") from exc
        if (not isinstance(attempt, dict)
                or not isinstance(attempt.get("timestamp"), str)
                or not attempt["timestamp"]):
            raise PerformanceError(f"Attempt '{path.name}' is not a valid record.")
        # Normalised before anything sorts or compares it, so records written
        # at either precision share one ordering.
        attempt["timestamp"] = _canonical_timestamp(attempt["timestamp"])
        attempts.append(attempt)
    attempts.sort(key=lambda a: (a["timestamp"], a.get("attempt_id", "")))
    return attempts


def aggregate_topics(attempts: list[dict], document_id: str | None = None) -> dict:
    """Aggregate an already-read list of attempts by topic.

    Separated from topic_performance() so a caller that has already read the
    history can aggregate *that* list rather than reading the directory a
    second time. SF-20 builds its whole view from one snapshot this way: two
    reads can straddle a submission, and then the summary and the topic rows
    describe different sets of attempts.

    Args:
        attempts: attempts as stored, in any order.
        document_id: restrict to one document, or None for all of them.
    """
    totals: dict[str, dict] = {}
    display: dict[str, str] = {}
    for attempt in attempts:
        if document_id is not None and attempt.get("document_id") != document_id:
            continue
        # Contract rule 3: 'graded' is the only filter. Topics may be present
        # on an ungraded attempt and must still not reach the aggregate.
        if not attempt.get("graded"):
            continue
        for label in attempt.get("topics") or []:
            # Keyed by casefold, not by the label as written: SF-13 may label
            # one chunk "Routing" and another "routing", and SF-19 looks topics
            # up case-insensitively, so two capitalisations would become two
            # aggregates. The first spelling encountered is displayed.
            key = label.casefold()
            display.setdefault(key, label)
            entry = totals.setdefault(key, {
                "attempts": 0, "score": 0, "max_score": 0, "last_seen": ""})
            # Rule 5: an attempt spanning two topics counts once for each, so
            # per-topic totals do not sum to the student's overall score.
            entry["attempts"] += 1
            entry["score"] += attempt.get("score", 0)
            entry["max_score"] += attempt.get("max_score", 0)
            entry["last_seen"] = max(entry["last_seen"], attempt["timestamp"])

    for entry in totals.values():
        # Rule 6: 0.0, never undefined. SF-19 sorts on this.
        entry["accuracy"] = (round(entry["score"] / entry["max_score"], 4)
                             if entry["max_score"] else 0.0)
    return {display[key]: entry for key, entry in totals.items()}


def topic_performance(document_id: str | None = None,
                      directory: Path | None = None) -> dict:
    """Aggregate graded attempts by topic, reading the stored history.

    Args:
        document_id: restrict to one document. None aggregates across
            everything the student has practised.

    Returns:
        {topic: {attempts, score, max_score, accuracy, last_seen}}. An empty
        dict when nothing has been practised — that is not an error.

    Raises:
        PerformanceError: a stored attempt could not be read.
    """
    return aggregate_topics(_load_attempts(directory), document_id)


def attempt_history(document_id: str | None = None, limit: int | None = None,
                    directory: Path | None = None) -> list[dict]:
    """Stored attempts, most recent first — SF-20's input.

    Ungraded attempts are included: they are part of what the student did, and
    only the aggregates exclude them.
    """
    if limit is not None and (type(limit) is not int or limit < 1):
        raise PerformanceError(f"limit must be a positive integer, not {limit!r}.")
    attempts = [a for a in reversed(_load_attempts(directory))
                if document_id is None or a.get("document_id") == document_id]
    return attempts[:limit] if limit is not None else attempts
