"""An ``ErrorDetail``'s ``errors`` entries share one node budget when written (#751): each
entry was walked with a budget of its own, so ``MAX_NODES`` bounded each entry, not the
envelope, however many entries a caller or a combined ``ParseError`` handed it."""

from treaty import ErrorDetail
from treaty._envelope import CUT, MAX_NODES, json_safe


def _values(value: object) -> int:
    """The values written, not counting what was cut to ``...``"""
    if value == CUT:
        return 0
    if isinstance(value, dict):
        return 1 + sum(_values(v) for v in value.values())
    if isinstance(value, list):
        return 1 + sum(_values(v) for v in value)
    return 1


def _errors(detail: ErrorDetail) -> list[object]:
    written = detail.to_json()["errors"]
    assert isinstance(written, list)
    return written


def test_the_errors_entries_share_one_budget() -> None:
    entries = [{"message": f"e{i}", "context": {"v": list(range(6000))}} for i in range(3)]
    errors = _errors(ErrorDetail("ARG_ERROR", "Bad", retryable=False, errors=entries))
    assert sum(_values(e) for e in errors) <= MAX_NODES
    first, second, third = errors
    assert first == {"message": "e0", "context": {"v": list(range(6000))}}
    assert isinstance(second, dict)
    assert second["message"] == "e1"
    assert second["context"]["v"][0] == 0
    assert second["context"]["v"][-1] == CUT
    # Past the budget an entry is still a mapping of its keys
    assert third == {"message": CUT, "context": CUT}


def test_an_entry_under_the_budget_is_written_as_before() -> None:
    deep: list[object] = [1]
    for _ in range(40):
        deep = [deep]
    looped: dict[str, object] = {"message": "loop"}
    looped["self"] = looped
    entries = [{"message": "deep", "v": deep}, looped]
    detail = ErrorDetail("ARG_ERROR", "Bad", retryable=False, errors=entries)
    assert detail.errors is not None
    assert _errors(detail) == [json_safe(dict(e)) for e in detail.errors]
