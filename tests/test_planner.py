from unittest.mock import Mock

import pytest

from fixtures import performance
from planner import plan_practice, rank_topics, select_topic


def test_weakest_topic_selected_from_contract_fixture():
    topics = ["Routing", "Interpolation", "Operators"]
    assert rank_topics(topics, performance.topic_performance()) == [
        "Operators", "Interpolation", "Routing"
    ]


def test_only_active_document_topics_are_candidates():
    assert select_topic(["Interpolation"], performance.single_weak_topic()) == "Interpolation"


def test_cold_start_preserves_document_order_and_deduplicates():
    assert rank_topics(["Routing", "routing", "Operators"], {}) == ["Routing", "Operators"]
    assert select_topic([], {}) is None


def test_unpractised_topic_precedes_equally_ranked_measured_topic():
    records = performance.zero_max_score_topic()
    records["Routing"] = dict(records["Operators"], attempts=1, max_score=1)
    assert rank_topics(["Routing", "Operators", "New"], records) == [
        "Operators", "New", "Routing"
    ]


def test_accuracy_ties_prioritise_the_least_recent_topic():
    records = performance.topic_performance()
    records["Operators"]["accuracy"] = records["Interpolation"]["accuracy"]
    assert select_topic(["Operators", "interpolation"], records) == "interpolation"


def test_plan_reads_active_document_and_selects_matching_source_chunks():
    chunks = [
        {"chunk_id": 0, "topics": ["Routing"]},
        {"chunk_id": 1, "topics": ["Operators", "Interpolation"]},
        {"chunk_id": 2, "topics": ["operators"]},
        {"chunk_id": 3},
    ]
    reader = Mock(return_value=performance.topic_performance())
    store = {"document_id": performance.DOCUMENT_ID, "chunks": chunks}

    assert plan_practice(store, reader) == ("Operators", chunks[1:3])
    reader.assert_called_once_with(performance.DOCUMENT_ID)


def test_plan_handles_an_untagged_store_without_querying_history():
    reader = Mock()
    assert plan_practice({"chunks": [{"chunk_id": 0}]}, reader) == (None, [])
    reader.assert_not_called()


def test_plan_propagates_history_read_failure():
    reader = Mock(side_effect=OSError("history could not be read"))
    store = {"document_id": "doc", "chunks": [{"topics": ["Operators"]}]}
    with pytest.raises(OSError, match="history could not be read"):
        plan_practice(store, reader)
