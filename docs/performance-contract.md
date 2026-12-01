# Performance record contract (SF-18 → SF-19, SF-20)

**Status:** proposed by Abdullah Aqeel Khan (Product Owner, Sprint 4), 29 Nov 2026
**Agreed at:** Sprint 4 planning · **Awaiting:** Husnain (SF-19), Usman (SF-20)

SF-18 records what a student got right and wrong, per topic. SF-19 reads it to
decide what to practise next. SF-20 reads it to show progress over time.

Sprint 3 lost its first five days because the equivalent interface was written
on day 5 instead of at planning. This sprint has a worse shape — SF-18 feeds
both SF-19 and SF-20, and SF-21 depends on all three — so this file exists
before any of them starts. SF-19 and SF-20 are built against
`tests/fixtures/performance.py` while SF-18 is still in review.

Neither side changes this shape unilaterally. A change is raised in the group
chat and this file is updated in the same commit as the code.

---

## A prerequisite SF-18 has to fix first

Topics do not currently reach the vector store.

`chunking.index_document()` is `extract → chunk → embed`. It never calls
`topics.tag_chunks()`. The only caller of `tag_chunks` is
`topics.topics_for_pdf()`, used by `app.py` to list a document's topics — and
that function re-extracts and re-chunks the PDF from scratch, tags those chunks
in memory, returns the label names, and discards the tagged chunks.

So a chunk loaded from the store has `chunk_id`, `page`, `text` and `embedding`,
and no `topics`. A grading result gives SF-18 `chunk_id`s and a `source_page`.
There is nothing to join a topic on.

**SF-18 folds tagging into indexing:**

```python
def index_document(pdf_path: str) -> list[dict]:
    from extract import extract_pages
    from topics import tag_chunks
    return embed_chunks(tag_chunks(chunk_pages(extract_pages(pdf_path))))
```

This is net cheaper, not more expensive. `topics_for_pdf()` already spends one
tagging call per document; afterwards it can read labels off the store instead
of re-extracting, re-chunking and re-tagging. The app currently processes every
uploaded PDF twice.

Existing stores have no `topics` key. `vector_store` already discards a store
whose indexing fingerprint does not match, so SF-18 adds tagging to that
fingerprint and old stores rebuild on next use rather than being served without
labels.

---

## The structures

### An attempt — one submitted answer

```python
{
    "attempt_id":  str,          # uuid4 hex
    "document_id": str,          # vector_store.document_id(), the SHA-256 prefix
    "timestamp":   str,          # ISO-8601 UTC with microseconds, e.g.
                                 # "2026-11-29T11:40:00.123456Z". Second
                                 # resolution ties when two answers land in
                                 # the same second, leaving history order and
                                 # the aggregate's display label arbitrary.

    "question":      str,
    "question_type": str,        # "short_answer" | "multiple_choice"
    "source_page":   int,

    "topics": [str],             # topics of the chunks the mark actually rested on

    "graded":    bool,           # False when the answer could not be marked
    "reason":    str | None,     # why not, when graded is False
    "score":     int,            # 0 when graded is False
    "max_score": int,
}
```

### Topic performance — the aggregate SF-19 reads

```python
{
    "<topic>": {
        "attempts":    int,      # graded attempts only
        "score":       int,      # points earned across those attempts
        "max_score":   int,      # points available across those attempts
        "accuracy":    float,    # score / max_score, 0.0 when max_score is 0
        "last_seen":   str,      # ISO-8601 timestamp of the most recent attempt
    },
}
```

---

## Rules all three stories rely on

1. **Topics come from the evidence chunks, never from a page sweep.**
   For a free-text answer, the evidence is the chunks named in the grading
   result's `covered` and `missed`. For a multiple-choice answer, it is the
   chunks in the question's `source_evidence`, which SF-12 attaches when the
   question is validated. A page may hold chunks on several topics — crediting
   every chunk on `source_page` would credit Congestion Control for a question
   only Routing supports.

   **When the result carries no evidence of its own, fall back to the
   question's `source_evidence`.** This is not only the multiple-choice path.
   `grade_answer()` returns `covered: []` and `missed: []` for a blank
   submission, so the free-text rule alone would give a blank answer
   `topics: []` even against a well-grounded question. The resolution order is
   therefore:

   1. the result's `covered` + `missed` chunk ids, when it has them
   2. otherwise the question's `source_evidence` chunk ids
   3. otherwise `topics: []`

   Step 3 is reached only when the question itself was never grounded —
   SF-12 sets `source_evidence: []` for a question it could not verify. Such an
   attempt is recorded and contributes to no topic. It is never attributed by
   page as a fallback: an unverifiable question is exactly the one whose topic
   should not be guessed.

2. **Scoring is per question type, and the two are not interchangeable.**

   | Type | `score` | `max_score` |
   |---|---|---|
   | `short_answer` | SF-15's rubric score, 0–5 | 5 |
   | `multiple_choice` | 1 if `is_correct` else 0 | 1 |

   A multiple-choice answer is one bit of evidence; a graded free-text answer is
   a five-point rubric with partial credit. Recording an MCQ as 5/5 would let
   one lucky guess outweigh a carefully marked essay in SF-19's ordering. At
   weight 1, five correct MCQs on a topic carry about as much as one full-marks
   written answer, which is the intended relationship.

   Every attempt stores `question_type`, so SF-19 may weigh them differently
   again if the ordering proves wrong — but it starts from these.

3. **An ungraded attempt is not a wrong answer.** When `graded` is `False` —
   retrieval found nothing, or the answer was blank — the attempt is stored for
   SF-20's history but excluded from every aggregate in topic performance.
   Counting a retrieval failure as a zero would teach the planner that the
   student is weak at a topic the system failed to retrieve.

   An ungraded attempt may still carry topics: a blank submission against a
   well-grounded question has known evidence and therefore known topics. The
   writer does not clear them. Topics and `graded` are independent, and the
   aggregate filters on `graded` alone.

4. **Attempts are append-only; aggregates are derived.** Nothing stores a
   running total. `topic_performance()` recomputes from the attempt list each
   call, so SF-19's view and SF-20's view cannot drift apart.

5. **An attempt spanning several topics counts once for each.** A question whose
   chunks carry "Interpolation" and "Operators" adds its score and max_score to
   both. Topic accuracy is therefore per-topic, and the totals across topics do
   not sum to the student's overall score. That is intended.

6. **`accuracy` is 0.0, never undefined, when `max_score` is 0.** SF-19 sorts on
   it and must not special-case a missing value.

7. **Failures are exceptions.** A corrupt or unreadable history raises
   `PerformanceError`; it is never silently treated as an empty history, which
   would read as a student who has never practised.

---

## The three functions

```python
record_attempt(result: dict, question: dict, store: dict) -> dict
    # result:   a grading result from SF-15, or an evaluation result from SF-14
    # question: the validated question the answer was given to — supplies the
    #           question text, question_type and source_evidence, none of which
    #           SF-14's result carries
    # store:    the document's store, for resolving chunk ids to topics
    # returns the stored attempt

topic_performance(document_id: str | None = None) -> dict
    # None aggregates across every document the student has practised

attempt_history(document_id: str | None = None, limit: int | None = None) -> list[dict]
    # most recent first; SF-20's input
```

---

## Storage

**One file per attempt**, at `.progress/attempts/<attempt_id>.json`, each
holding a single attempt object. `.progress/` is gitignored alongside `.stores/`.

This is the answer to concurrency rather than a lock. A single `history.json`
would require read, append, write — and two submissions completing together
both read the same list, and the second write silently drops the first
student's attempt. Streamlit reruns the script per interaction, so this is not
a theoretical race.

With one file per attempt there is no read-modify-write to serialise. Each
write is a fresh file under a `uuid4` name, written to a temporary file in the
same directory and moved into place with `os.replace`, as
`vector_store.build_store()` does. Two concurrent writers cannot collide
because they are never writing the same path, and a crash mid-write leaves a
temporary file rather than a corrupt history.

Reads glob the directory. `topic_performance()` and `attempt_history()` both
load every attempt file and filter in memory; a file that fails to parse raises
`PerformanceError` naming it, rather than being skipped — a silently dropped
attempt is a wrong aggregate.

One directory rather than one per document: SF-19 compares topics across
everything the student has practised, and a per-document split would make the
common case a directory walk.

---

## Who does what

| | SF-18 (Abdullah) | SF-19 (Husnain) | SF-20 (Usman) |
|---|---|---|---|
| Writes | attempts, and the topics fold into indexing | nothing | nothing |
| Reads | — | `topic_performance()` | `attempt_history()` |
| Resolves chunk ids to topics | yes | no | no |
| Touches `.progress/attempts/` | yes | no | no |

Until SF-18 merges, SF-19 and SF-20 are built and tested against
`tests/fixtures/performance.py`, which returns these structures with no file
access and no model call.
