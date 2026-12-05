"""
StudyForge — the student-facing interface (SF-5, SF-14, SF-21).

SF-21 joins the three stages into one flow: upload a document, practise
against it, and see how it is going. The composition itself lives in
`session.py` so that it can be tested; this module is rendering and state.

Two rules govern everything here, both forced by how Streamlit runs:

1. The whole script re-runs on every widget interaction. So nothing that costs
   a model call or writes to the history may sit in the render path. Marking an
   answer happens on an explicit submit, and the outcome is kept in session
   state and re-displayed on later runs rather than recomputed. The previous
   version marked a chosen option inline, which was free and idempotent; the
   moment an answer is also *recorded*, the same shape would write one attempt
   per re-run.

2. The uploaded PDF has to stay on disk for as long as it is the active
   document. The store's identity is a digest of the file's bytes, so a store
   cannot be found again once the upload has been deleted — and grading,
   planning and recording all need it after generation has finished.
"""

import hashlib
import os
import shutil
import tempfile

import streamlit as st

import session
from config import StudyForgeError
from pipeline import generate_from_pdf
from topics import document_topics
from vector_store import document_id

st.set_page_config(page_title="StudyForge", page_icon="📚", layout="centered")

st.title("📚 StudyForge")
st.caption("Agentic Exam-Preparation System — NUST CoEME")


# --------------------------------------------------------------------------
# The active document
# --------------------------------------------------------------------------

def _discard_active_document():
    """Forget the current document and everything derived from it."""
    directory = st.session_state.pop("pdf_dir", None)
    if directory:
        shutil.rmtree(directory, ignore_errors=True)
    for key in ("pdf_path", "store", "questions", "outcomes", "plan", "uploaded_pdf_key"):
        st.session_state.pop(key, None)


def _adopt(uploaded_file) -> str:
    """Persist the upload for the session and return its path.

    Written once per distinct upload. Re-written only when the bytes change, so
    a re-run does not rebuild the store or invalidate a batch of questions the
    student is halfway through.
    """
    digest = hashlib.sha256(uploaded_file.getbuffer()).hexdigest()
    upload_key = (getattr(uploaded_file, "name", None), digest)
    if st.session_state.get("uploaded_pdf_key") == upload_key:
        return st.session_state["pdf_path"]

    _discard_active_document()
    directory = tempfile.mkdtemp(prefix="studyforge-")
    path = os.path.join(directory, "document.pdf")
    with open(path, "wb") as handle:
        handle.write(uploaded_file.getbuffer())

    st.session_state["uploaded_pdf_key"] = upload_key
    st.session_state["pdf_dir"] = directory
    st.session_state["pdf_path"] = path
    return path


def _store():
    """The active document's store, prepared once and kept."""
    if "store" not in st.session_state:
        st.session_state["store"] = session.open_document(st.session_state["pdf_path"])
    return st.session_state["store"]


# --------------------------------------------------------------------------
# Rendering one question
# --------------------------------------------------------------------------

def _render_outcome(outcome: dict, question: dict):
    """Show a mark, its explanation, and whether it was saved."""
    if not outcome["graded"]:
        st.info(outcome["reason"] or "This answer was not marked.")
    elif question["question_type"] == "multiple_choice":
        if outcome["is_correct"]:
            st.success("Correct.")
        else:
            st.error(f"Incorrect. Correct answer: "
                     f"{question['options'][outcome['correct_option']]}")
    else:
        st.metric("Score", f"{outcome['score']} / {outcome['max_score']}")
        if outcome["feedback"]:
            st.markdown(outcome["feedback"])
            if outcome["cited_pages"]:
                pages = ", ".join(str(page) for page in outcome["cited_pages"])
                st.caption(f"Drawn from page {pages}")
        elif outcome.get("feedback_error"):
            # The mark stands; only the explanation is missing, and saying so
            # is better than a blank space where feedback should be.
            st.caption("Your answer was marked, but the explanation could not "
                       "be generated just now.")
        if outcome["missed"]:
            with st.expander(f"{len(outcome['missed'])} point(s) not covered"):
                for point in outcome["missed"]:
                    st.write(f"- {point['point']}")

    if not outcome["recorded"]:
        st.warning("This answer was not saved to your history, so it will not "
                   "appear in your progress.")


def _practice_question(question: dict, idx: int, batch_id: int):
    """One question: prompt, input, submit, and its outcome once marked."""
    outcomes = st.session_state.setdefault("outcomes", {})
    key = (batch_id, idx)

    left, right = st.columns([3, 1])
    with left:
        st.caption(f"**TYPE:** `{question['question_type'].upper()}`")
    with right:
        st.caption(f"📍 **Source:** Page {question['source_page']}")

    st.subheader(f"Q{idx}. {question['question']}")

    if not session.is_answerable(question):
        st.warning(question.get("grounding_warning")
                   or "This question failed its source-grounding check and is "
                      "not marked.")
        st.divider()
        return

    answered = key in outcomes
    if question["question_type"] == "multiple_choice":
        options = question.get("options", [])
        chosen = st.radio("Choose an option:", options=range(len(options)),
                          format_func=lambda i, opts=options: opts[i], index=None,
                          key=f"choice_{batch_id}_{idx}", disabled=answered)
        submission = chosen
    else:
        submission = st.text_area("Your answer:", key=f"text_{batch_id}_{idx}",
                                  disabled=answered, height=100)

    # The guard. `outcomes` is the record of what has already been marked, so a
    # re-run re-displays rather than re-submits, and a second click on a
    # question already answered cannot write a second attempt for it.
    if not answered and st.button("Submit answer", key=f"submit_{batch_id}_{idx}"):
        try:
            with st.spinner("Marking your answer..."):
                outcomes[key] = session.submit(question, submission, _store())
        except StudyForgeError as exc:
            st.error(str(exc))

    if key in outcomes:
        _render_outcome(outcomes[key], question)

    if question.get("source_evidence"):
        # Kept visible on every answerable question, marked or not: DoD §3 asks
        # that generated content stay traceable to its source material, and
        # SF-17's UI test holds this interface to it.
        st.caption("Source support checked")
        with st.expander("View supporting passages"):
            for evidence in question["source_evidence"]:
                st.write(evidence["quote"])
                st.caption(f"Page {evidence['page']}")
    st.divider()


# --------------------------------------------------------------------------
# The progress view (SF-20)
# --------------------------------------------------------------------------

STANDING_LABEL = {"mastered": "🟢 Mastered", "practising": "🟡 Practising",
                  "struggling": "🔴 Needs work", "unassessed": "⚪ Not yet assessed"}
TREND_LABEL = {"improving": "↗ improving", "declining": "↘ declining",
               "steady": "→ steady", "unknown": ""}


def _render_progress(view: dict):
    summary = view["summary"]
    if not summary["total"]:
        st.info("You have not answered anything yet. Practice questions appear "
                "in your progress as soon as you submit them.")
        return

    first, second, third = st.columns(3)
    first.metric("Answers submitted", summary["total"])
    second.metric("Accuracy", f"{round(summary['accuracy'] * 100)}%")
    third.metric("Study sessions", summary["sessions"])
    if summary["ungraded"]:
        st.caption(f"{summary['ungraded']} answer(s) were not marked and are "
                   "excluded from the accuracy above.")

    st.subheader("Topics")
    # Not "the order SF-19 serves practice in": SF-19 ranks an unpractised
    # topic ahead of a measured weak one, and an unpractised topic has no
    # attempts so it never appears in this list at all. The two orders are
    # related but not the same, and saying they are made the planner look
    # broken whenever it recommended a topic absent from this table.
    st.caption("Measured topics, weakest first. Topics you have not practised "
               "yet do not appear here — the planner serves those first.")
    for topic in view["topics"]:
        row, standing = st.columns([3, 2])
        with row:
            st.write(f"**{topic['topic']}** — {topic['score']}/{topic['max_score']}"
                     f" ({round(topic['accuracy'] * 100)}%)")
            st.progress(topic["accuracy"])
        with standing:
            st.write(STANDING_LABEL.get(topic["standing"], topic["standing"]))
            trend = TREND_LABEL.get(topic["trend"], "")
            if trend:
                st.caption(trend)

    st.subheader("Sessions")
    for day in view["sessions"]:
        marked = [a for a in day["attempts"] if a.get("graded")]
        with st.expander(f"{day['date']} — {len(day['attempts'])} answer(s), "
                         f"{day['score']}/{day['max_score']}"):
            for item in day["attempts"]:
                mark = (f"{item['score']}/{item['max_score']}"
                        if item.get("graded") else "not marked")
                st.write(f"- {item['question']} — **{mark}**")
            if not marked:
                st.caption("None of these were marked.")


# --------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------

st.markdown("---")
st.header("1. Upload Course Material")
uploaded_file = st.file_uploader(
    "Upload a course PDF to generate practice questions", type=["pdf"])

if uploaded_file is None:
    _discard_active_document()
    st.info("Please upload a PDF file to get started.")
    st.markdown("---")
    st.header("Your progress")
    st.caption("Across every document you have practised.")
    try:
        _render_progress(session.progress())
    except StudyForgeError as exc:
        st.error(str(exc))
else:
    pdf_path = _adopt(uploaded_file)
    st.success(f"File uploaded: **{uploaded_file.name}**")

    practice_tab, progress_tab = st.tabs(["Practice", "Progress"])

    with practice_tab:
        if st.button("Identify Topics"):
            # Read from the indexed store, not from a second tagging pass.
            # SF-18 moved tagging into indexing precisely so there would be one
            # set of labels; topics_for_pdf() re-extracts and re-tags the same
            # PDF, and two independent taggings of the same chunks can disagree
            # — leaving this list contradicting the topic SF-19 recommends.
            # Listing a document's topics needs its chunks, so building the
            # store here is the work the action actually asks for.
            try:
                with st.spinner("Reading the document and identifying topics..."):
                    found = document_topics(_store()["chunks"])
            except StudyForgeError as exc:
                st.error(str(exc))
                found = None
            if found:
                st.subheader("Topics in this document")
                st.write(" · ".join(f"`{topic}`" for topic in found))
                st.caption(f"{len(found)} topics identified.")

        if st.button("Suggest what to practise"):
            try:
                with st.spinner("Checking your history..."):
                    topic, chunks = session.next_topic(_store())
            except StudyForgeError as exc:
                st.error(str(exc))
            else:
                if topic is None:
                    st.info("This document has no tagged topics to plan over.")
                else:
                    # "Practise next", not "weakest": SF-19 treats an
                    # unpractised topic as priority ahead of a measured weak
                    # one, so the topic it returns is frequently one the
                    # student has no score for. Calling that their weakest
                    # topic states something the system has not measured, and
                    # contradicts the progress table next to it.
                    st.info(f"Practise next: **{topic}** "
                            f"({len(chunks)} source passage(s)). The planner "
                            "serves topics you have not been tested on before "
                            "returning to measured weak ones.")

        if st.button("Generate Questions", type="primary"):
            try:
                with st.spinner("Analyzing document and generating questions..."):
                    st.session_state["questions"] = generate_from_pdf(pdf_path)
                    st.session_state["batch_id"] = st.session_state.get("batch_id", 0) + 1
                    st.session_state["outcomes"] = {}
            except StudyForgeError as exc:
                st.error(str(exc))
                st.session_state.pop("questions", None)

        questions = st.session_state.get("questions")
        if questions:
            batch_id = st.session_state.get("batch_id", 0)
            st.markdown("---")
            st.header("2. Practice Questions")
            answered = len(st.session_state.get("outcomes", {}))
            st.caption(f"{answered} of {len(questions)} answered.")
            for position, question in enumerate(questions, start=1):
                _practice_question(question, position, batch_id)

    with progress_tab:
        st.caption("This document only.")
        # document_id() over _store(), deliberately. Streamlit renders every
        # tab on every run, so _store() here indexed the upload — chunking,
        # tagging and embedding — before the student had asked for anything,
        # and a provider outage then broke the progress view even though
        # reading a stored history needs no provider at all. The identity is a
        # digest of the file's bytes, which is all this view wants. Indexing
        # stays with the actions that need chunks.
        try:
            _render_progress(session.progress(document_id(pdf_path)))
        except StudyForgeError as exc:
            st.error(str(exc))
