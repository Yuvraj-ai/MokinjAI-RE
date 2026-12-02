import pytest

from app.services.reasoning_levels import (
    LEVELS,
    ReasoningLevelsError,
    levels_from_langchain,
    normalise_reasoning_levels,
)


def test_levels_are_the_closed_set_in_order():
    assert LEVELS == ("off", "minimal", "low", "medium", "high", "xhigh", "max")


def test_rows_are_sorted_and_trimmed():
    assert normalise_reasoning_levels(
        [{"level": "high", "api_value": " high "}, {"level": "off", "api_value": ""}]
    ) == [{"level": "off", "api_value": None}, {"level": "high", "api_value": "high"}]


def test_off_keeps_a_given_value():
    assert normalise_reasoning_levels([{"level": "off", "api_value": "none"}]) == [
        {"level": "off", "api_value": "none"}
    ]


def test_empty_list_means_explicitly_no_levels_and_none_means_not_set():
    assert normalise_reasoning_levels([]) == []
    assert normalise_reasoning_levels(None) is None


def test_levels_from_langchain_keep_the_offered_ui_levels():
    assert levels_from_langchain({"reasoning_effort_levels": ["minimal", "low", "high"]}) == [
        {"level": "low", "api_value": "low"},
        {"level": "high", "api_value": "high"},
    ]
    assert levels_from_langchain({}) is None


@pytest.mark.parametrize(
    "raw, word",
    [
        ([{"level": "ultra", "api_value": "u"}], "ultra"),
        ([{"level": "low", "api_value": ""}], "low"),
        ([{"level": "low", "api_value": "   "}], "low"),
        ([{"level": "low", "api_value": "a"}, {"level": "low", "api_value": "b"}], "twice"),
        (["low"], "level"),
    ],
)
def test_invalid_rows_name_the_problem(raw, word):
    with pytest.raises(ReasoningLevelsError, match=word):
        normalise_reasoning_levels(raw)
