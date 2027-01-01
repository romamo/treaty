"""Two mapping keys that print the same text both stay in ``json_safe``'s output, the
later one suffixed ``#2``, ``#3``, as the redaction walk keeps them (#589)."""

import pytest

from treaty._envelope import json_safe


def test_an_int_key_and_a_str_key_that_print_the_same_are_both_kept() -> None:
    assert json_safe({1: "a", "1": "b"}) == {"1": "a", "1#2": "b"}


class One:
    def __str__(self) -> str:
        return "1"


def test_a_third_key_with_the_same_text_takes_the_next_suffix() -> None:
    assert json_safe({1: "a", "1": "b", One(): "c"}) == {"1": "a", "1#2": "b", "1#3": "c"}


def test_a_colliding_key_skips_a_suffix_a_real_key_took() -> None:
    assert json_safe({"1#2": "x", 1: "a", "1": "b"}) == {"1#2": "x", "1": "a", "1#3": "b"}


def test_a_nested_mapping_keeps_both_entries() -> None:
    assert json_safe({"outer": {1: "a", "1": "b"}}) == {"outer": {"1": "a", "1#2": "b"}}


def test_a_mapping_without_colliding_text_is_unchanged() -> None:
    table = {"a": 1, 2: "b", 3.5: [None], "nested": {"x": True}}
    shown = json_safe(table)
    assert shown == {"a": 1, "2": "b", "3.5": [None], "nested": {"x": True}}
    assert isinstance(shown, dict)
    assert list(shown) == ["a", "2", "3.5", "nested"]


class Unprintable:
    def __str__(self) -> str:
        raise ValueError("no text")


@pytest.mark.parametrize(
    ("table", "shown"),
    [
        ({1: "a", "1": "b"}, {1: "a", "1#2": "b"}),
        ({"1": "a", 1: "b"}, {"1": "a", "1#2": "b"}),
        # A True or None key is written as True or None, which no "true" or "null" takes
        ({True: 1, "true": 2}, {True: 1, "true": 2}),
        ({"true": 1, True: 2}, {"true": 1, True: 2}),
        ({None: 1, "null": 2}, {None: 1, "null": 2}),
        ({True: 1, "True": 2}, {True: 1, "True#2": 2}),
        ({"None": 1, None: 2}, {"None": 1, "None#2": 2}),
        ({1.5: 1, "1.5": 2}, {1.5: 1, "1.5#2": 2}),
        ({"1#2": "x", 1: "a", "1": "b"}, {"1#2": "x", 1: "a", "1#3": "b"}),
        ({"outer": {"1": "a", 1: "b"}}, {"outer": {"1": "a", "1#2": "b"}}),
    ],
)
def test_kept_keys_written_as_the_same_text_are_both_kept(
    table: dict[object, object], shown: dict[object, object]
) -> None:
    # A key keep_keys keeps whose text another took is written as text (#681); the
    # envelope and the plain line write a key by its str(), not as json.dumps does (#825)
    safe = json_safe(table, keep_keys=True)
    assert safe == shown
    assert isinstance(safe, dict)
    assert [type(k) for k in safe] == [type(k) for k in shown]
    assert len({str(k) for k in safe}) == len(table)


@pytest.mark.parametrize(
    ("table", "shown"),
    [
        ({"outer": {True: 1, "true": 2}}, {"outer": {True: 1, "true#2": 2}}),
        ({"outer": {"true": 1, True: 2}}, {"outer": {"true": 1, "True": 2}}),
        ({"outer": {None: 1, "null": 2}}, {"outer": {None: 1, "null#2": 2}}),
        ({"outer": {True: 1, "True": 2}}, {"outer": {True: 1, "True#2": 2}}),
        ({"outer": [{True: 1, "true": 2}]}, {"outer": [{True: 1, "true#2": 2}]}),
        ({"outer": {True: 1, "false": 2}}, {"outer": {True: 1, "false": 2}}),
    ],
    ids=["bool", "bool-after", "none", "bool-text", "in-list", "no-collision"],
)
def test_a_nested_kept_key_is_judged_by_both_of_its_spellings(
    table: dict[object, object], shown: dict[object, object]
) -> None:
    # Below the top level the plain line writes a kept key as json.dumps spells it, True
    # as true, and the envelope as its str(), True as True: a clash with either is one
    assert json_safe(table, keep_keys=True) == shown


def test_kept_keys_without_a_collision_stay_as_they_are() -> None:
    safe = json_safe({True: 1, None: 2, 1.5: 3, 4: 5, "a": 6}, keep_keys=True)
    assert safe == {True: 1, None: 2, 1.5: 3, 4: 5, "a": 6}
    assert isinstance(safe, dict)
    assert [type(k) for k in safe] == [bool, type(None), float, int, str]


def test_a_placeholder_and_a_real_key_spelled_as_it_are_both_kept() -> None:
    assert json_safe({"[UNPRINTABLE]": 1, Unprintable(): 2}) == {
        "[UNPRINTABLE]": 1,
        "[UNPRINTABLE]#2": 2,
    }
    assert json_safe({Unprintable(): 1, "[UNPRINTABLE]": 2}) == {
        "[UNPRINTABLE]": 1,
        "[UNPRINTABLE]#2": 2,
    }
