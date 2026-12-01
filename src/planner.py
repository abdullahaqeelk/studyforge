"""Rank document topics for adaptive practice using SF-18's performance aggregate."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from topics import document_topics


def rank_topics(topics: Iterable[str], performance: dict[str, dict]) -> list[str]:
    """Return distinct document topics in practice priority order.

    Lower accuracy comes first. At equal accuracy, an unpractised topic comes
    before a measured one, then the least recently practised topic comes first.
    Remaining ties keep document order, which also provides the cold start.
    Pass the active document's topics and the aggregate from
    `topic_performance(document_id)`.
    """
    records = {topic.casefold(): record for topic, record in performance.items()}
    labels = {}
    for topic in topics:
        labels.setdefault(topic.casefold(), topic)

    def priority(key: str) -> tuple[float, bool, str]:
        record = records.get(key)
        if record is None or record["attempts"] == 0:
            return 0.0, False, ""
        return record["accuracy"], True, record["last_seen"]

    return [labels[key] for key in sorted(labels, key=priority)]


def select_topic(topics: Iterable[str], performance: dict[str, dict]) -> str | None:
    """Return the highest-priority topic, or None if the document has no topics."""
    return next(iter(rank_topics(topics, performance)), None)


def plan_practice(
    store: dict, read_topic_performance: Callable[[str], dict[str, dict]]
) -> tuple[str | None, list[dict]]:
    """Select a topic and its source chunks for the active study document.

    `store` is the document's topic-tagged vector store. Pass SF-18's
    `topic_performance` as the reader. Its errors propagate to the caller.
    Returns (None, []) when there are no tagged topics to serve.
    """
    chunks = store["chunks"]
    tagged_chunks = [chunk for chunk in chunks if chunk.get("topics")]
    if not tagged_chunks:
        return None, []

    topics = document_topics(tagged_chunks)
    performance = read_topic_performance(store["document_id"])
    topic = rank_topics(topics, performance)[0]
    topic_key = topic.casefold()
    return topic, [
        chunk for chunk in tagged_chunks
        if any(label.casefold() == topic_key for label in chunk["topics"])
    ]
