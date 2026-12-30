"""Two mapping keys that print the same text both stay in ``json_safe``'s output, the
later one suffixed ``#2``, ``#3``, as the redaction walk keeps them (#589)."""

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


def test_a_placeholder_and_a_real_key_spelled_as_it_are_both_kept() -> None:
    assert json_safe({"[UNPRINTABLE]": 1, Unprintable(): 2}) == {
        "[UNPRINTABLE]": 1,
        "[UNPRINTABLE]#2": 2,
    }
    assert json_safe({Unprintable(): 1, "[UNPRINTABLE]": 2}) == {
        "[UNPRINTABLE]": 1,
        "[UNPRINTABLE]#2": 2,
    }
