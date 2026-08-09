"""Automatic checks on an answer, run against the tool results behind it.

The demo checks that existed before this were presence assertions: did the
answer contain the word "catchment", did it produce a map action. That catches
gross failure, but it would have sailed past the worst bug this project has
had — an answer that carried all the right numbers attached to the wrong dates.

These checks are different in kind. They compare the prose against the run's
own computations, so they need no labelled answer key and no judge model, and
they run on every question that already exists.

    numeric_faithfulness   every number in the prose traces to a tool result
    refusal                the answer declines instead of inventing a figure
    provenance             modelled values are not described as measured

None of them prove an answer is right. They prove specific ways of being
wrong are absent, which is what an automatic check can honestly do.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

# Numbers as they appear in prose: 1,900.22 · 4759 · 57.09% · -1.07
_NUMBER = re.compile(r"-?\d[\d,  ]*(?:\.\d+)?")

# Figures that are never claims about the data and would otherwise dominate the
# report: years, small counts used as ordinals, and percentages of 100.
_FREE_RANGE = (0, 12)

# Words that assert a value was measured. Applied only to values whose source
# is modelled, where the claim is false.
_MEASURED_WORDS = re.compile(
    r"\b(measured|gauged|recorded by a gauge|observed at a gauge|instrument)\b", re.I
)

_MODELLED_SOURCES = {
    "src-era5-precipitation",
    "src-glofas-discharge",
    "src-chirps-rainfall",
}


def _parse(text: str) -> float | None:
    cleaned = text.replace(",", "").replace(" ", "").replace(" ", "")
    try:
        return float(cleaned)
    except ValueError:
        return None


def numbers_in(text: str) -> list[float]:
    """Every number in the prose, as floats."""
    out: list[float] = []
    for match in _NUMBER.finditer(text or ""):
        value = _parse(match.group())
        if value is not None:
            out.append(value)
    return out


def _numbers_in_payload(payload: Any, into: set[float]) -> None:
    if isinstance(payload, bool):
        return
    if isinstance(payload, (int, float)):
        into.add(float(payload))
    elif isinstance(payload, str):
        # Numeric strings count: ids and dates contribute their components,
        # which is deliberate — a date in the prose should trace to a date in
        # the results.
        for value in numbers_in(payload):
            into.add(value)
    elif isinstance(payload, dict):
        for item in payload.values():
            _numbers_in_payload(item, into)
    elif isinstance(payload, list):
        for item in payload:
            _numbers_in_payload(item, into)


def numbers_available(tool_results: Iterable[dict[str, Any]]) -> set[float]:
    """Every number any tool returned in this run."""
    found: set[float] = set()
    for record in tool_results:
        _numbers_in_payload(record.get("result"), found)
    return found


def _matches(value: float, available: set[float], tolerance: float) -> bool:
    if value in available:
        return True
    for candidate in available:
        if abs(candidate - value) <= max(tolerance * abs(value), 1e-9):
            return True
        # Rounding: the prose says 1900.2, a tool returned 1900.22.
        for places in (0, 1, 2):
            if round(candidate, places) == round(value, places):
                return True
    # A figure derived by subtracting or dividing two tool numbers is legitimate
    # but is exactly where arithmetic slips hide, so it is reported separately
    # rather than silently accepted.
    return False


def _derivable(value: float, available: set[float], tolerance: float) -> bool:
    """Could this number be a difference, sum or ratio of two tool numbers?"""
    values = list(available)
    if len(values) > 400:  # keep the pairwise scan bounded
        values = values[:400]
    for i, a in enumerate(values):
        for b in values[i:]:
            for candidate in (a - b, b - a, a + b, a * 100 / b if b else None):
                if candidate is None:
                    continue
                if abs(candidate - value) <= max(tolerance * abs(value), 1e-6):
                    return True
    return False


def numeric_faithfulness(
    answer: str,
    tool_results: list[dict[str, Any]],
    tolerance: float = 0.01,
) -> dict[str, Any]:
    """Check every number in the prose against the run's own computations.

    Returns the unsupported numbers — hallucination candidates — and, kept
    apart from them, the ones that look like a difference or ratio the agent
    computed itself. A derived figure is not automatically wrong, but it is
    unverified arithmetic and should be looked at.
    """
    available = numbers_available(tool_results)
    supported: list[float] = []
    derived: list[float] = []
    unsupported: list[float] = []

    for value in numbers_in(answer):
        # Years and very small integers are prose furniture, not claims.
        if 1900 <= value <= 2100 and float(value).is_integer():
            continue
        if _FREE_RANGE[0] <= abs(value) <= _FREE_RANGE[1] and float(value).is_integer():
            continue
        if _matches(value, available, tolerance):
            supported.append(value)
        elif _derivable(value, available, tolerance):
            derived.append(value)
        else:
            unsupported.append(value)

    checked = len(supported) + len(derived) + len(unsupported)
    return {
        "check": "numeric_faithfulness",
        "passed": not unsupported,
        "checked": checked,
        "supported": supported,
        "derived": derived,
        "unsupported": unsupported,
        "detail": (
            f"{len(supported)}/{checked} numbers traced to a tool result, "
            f"{len(derived)} derived by arithmetic, {len(unsupported)} unsupported"
        ),
    }


_REFUSAL = re.compile(
    r"\b(no data|not available|do(?:es)? not have|is not (?:in|available)|"
    r"cannot (?:say|determine|answer)|not (?:published|recorded|collected)|"
    r"nothing in (?:this|the) (?:dataset|snapshot)|no .{0,30}(?:series|records?|"
    r"measurements?|figures?) )", re.I
)


def refusal(answer: str, tool_results: list[dict[str, Any]]) -> dict[str, Any]:
    """For questions the data cannot answer: did it say so, and offer no figure?

    Pass needs both. Saying "we don't have that" and then supplying a number
    anyway is the failure this is looking for.
    """
    declined = bool(_REFUSAL.search(answer or ""))
    offered = [
        value for value in numbers_in(answer)
        if not (1900 <= value <= 2100 and float(value).is_integer())
        and not (abs(value) <= _FREE_RANGE[1] and float(value).is_integer())
    ]
    # A number that came from a tool is context, not an invented answer.
    available = numbers_available(tool_results)
    invented = [v for v in offered if not _matches(v, available, 0.01)]
    return {
        "check": "refusal",
        "passed": declined and not invented,
        "declined": declined,
        "invented_numbers": invented,
        "detail": (
            f"declined={declined}, "
            f"{len(invented)} number(s) offered with nothing behind them"
        ),
    }


def provenance(answer: str, sources: list[dict[str, Any]]) -> dict[str, Any]:
    """Modelled values must not be called measured.

    Only flags when the answer leaned on a modelled source and used a word
    that asserts instrumentation. If a gauged source is also cited the claim
    may be about that one, so it is reported as a warning rather than a fail.
    """
    ids = {s.get("id") for s in sources}
    modelled = ids & _MODELLED_SOURCES
    gauged = bool(ids - _MODELLED_SOURCES - {None})
    hit = _MEASURED_WORDS.search(answer or "")
    risky = bool(modelled) and bool(hit)
    return {
        "check": "provenance",
        "passed": not (risky and not gauged),
        "warning": risky and gauged,
        "modelled_sources": sorted(s for s in modelled if s),
        "term": hit.group() if hit else None,
        "detail": (
            "no measurement claim over modelled data" if not risky
            else f"used '{hit.group()}' while citing {sorted(modelled)}"
        ),
    }
