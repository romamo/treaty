"""json_safe writes a set in one order on every run (#607): a set of strings iterates in
hash-seed order, so a clean set in an error context came out in a different order from run
to run, while a set that redaction touched came out sorted by its text. D-11 keeps set
arrays sorted in output."""

import json
import os
import subprocess
import sys

from treaty._envelope import json_safe

TAGS = frozenset({"delta", "alpha", "echo", "charlie", "bravo", "foxtrot", "golf"})

PROBE = """
import json
from treaty._envelope import json_safe
print(json.dumps(json_safe({"tags": set(%r), "frozen": frozenset(%r)})))
""" % (sorted(TAGS), sorted(TAGS))


def test_a_clean_set_comes_out_the_same_under_any_hash_seed() -> None:
    outputs = {
        subprocess.run(
            [sys.executable, "-c", PROBE],
            capture_output=True,
            text=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
            check=True,
        ).stdout
        for seed in ("1", "2", "3")
    }
    assert len(outputs) == 1
    data = json.loads(outputs.pop())
    assert data["tags"] == data["frozen"] == sorted(TAGS)


def test_a_clean_set_and_a_redacted_set_come_out_in_the_same_order() -> None:
    values = {3, 1, 2, 10}
    assert json_safe(values) == [1, 10, 2, 3]  # sorted by text, as redaction sorts
    assert json_safe({"s": values}) == {"s": [1, 10, 2, 3]}
