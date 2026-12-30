"""``LearnedSecrets`` and ``growing_replacer``: the secrets a run learns as it goes, each
replaced from the moment it is learned, in one pass however many are known (#565)"""

import threading

import pytest

from treaty._redact import LearnedSecrets, growing_replacer, replacer


def test_a_learned_secret_is_replaced_wherever_it_appears() -> None:
    learned = LearnedSecrets()
    learned.update({"tok-1111", "tok-2222-long"})
    redact = growing_replacer({"pin-1234"}, learned)
    assert redact("a tok-2222-long b tok-1111 c pin-1234 d") == (
        "a [REDACTED] b [REDACTED] c [REDACTED] d"
    )
    assert redact("tok-111") == "tok-111"


def test_the_longest_spelling_at_a_place_is_replaced_whole() -> None:
    # A fixed secret inside a longer learned one leaves none of the longer one behind
    learned = LearnedSecrets()
    learned.update({"xx-pin-1234-yy"})
    assert growing_replacer({"pin-1234"}, learned)("a xx-pin-1234-yy b") == "a [REDACTED] b"


def test_a_secret_overlapping_a_shorter_one_to_its_left_leaves_none_behind() -> None:
    # Leftmost first alone would replace "aaaab" and leave the rest of the longer secret
    learned = LearnedSecrets()
    learned.update({"aaaab"})
    redact = growing_replacer({"aaabcccccccc"}, learned)
    assert redact("x aaaabcccccccc y") == "x [REDACTED] y"


def test_a_learned_secret_an_escape_splits_is_replaced_as_replacer_does() -> None:
    learned = LearnedSecrets()
    learned.update({"hunter22"})
    text = "pw hun\x1b[0mter22"
    assert growing_replacer(set(), learned)(text) == replacer({"hunter22"})(text)
    assert "hunter22" not in growing_replacer(set(), learned)(text)


def test_a_spelling_shorter_than_the_redaction_minimum_is_refused() -> None:
    with pytest.raises(ValueError, match="at least 4"):
        LearnedSecrets().update({"abc"})


def test_secrets_learned_on_many_threads_are_all_kept() -> None:
    learned = LearnedSecrets()
    redact = growing_replacer(set(), learned)

    def add(start: int) -> None:
        for n in range(start, start + 500):
            learned.update({f"tok-{n:06d}"})

    threads = [threading.Thread(target=add, args=(k * 500,)) for k in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(learned) == 4000
    assert set(learned) == {f"tok-{n:06d}" for n in range(4000)}
    assert redact("tok-000000 tok-003999") == "[REDACTED] [REDACTED]"
