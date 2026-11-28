"""The subset of the Logging query language this emulator reads, and refuses the rest.

``ListLogEntries`` takes "a filter that chooses which log entries to return" in the
Logging query language
(https://docs.cloud.google.com/logging/docs/reference/v2/rest/v2/entries/list). That
language is large, and a simulator that IGNORED a filter it does not understand would
answer a question the caller did not ask -- the same failure mode the project calls "a
value invented in silence".

So the filter is read, or REFUSED: what this module does not parse raises
:class:`FilterError`, and the router turns that into the ``400 INVALID_ARGUMENT`` the API
publishes for a malformed filter. There is no third behaviour.

WHAT IS PUBLISHED HERE
----------------------
The vocabulary the official VPC Flow Logs pages use to select the flow logs
(https://docs.cloud.google.com/vpc/docs/access-flow-logs):

* ``logName="projects/PROJECT_ID/logs/compute.googleapis.com%2Fvpc_flows"``, and the
  OR-list form the same page publishes
  (``logName=("projects/.../compute.googleapis.com%2Fvpc_flows" OR "projects/.../networkmanagement.googleapis.com%2Fvpc_flows")``);
* ``resource.type="gce_subnetwork"`` (and the OR-list form
  ``resource.type=("vpc_flow_logs_config" OR "gce_subnetwork")``);
* ``resource.labels.subnetwork_name="SUBNET_NAME"``;
* ``jsonPayload.<path>="VALUE"``, ``jsonPayload.<path>!=VALUE`` and the existence form
  ``jsonPayload.<path>:*`` (the page publishes
  ``jsonPayload.dest_vpc.subnetwork_name!="SUBNET_NAME"`` and
  ``NOT jsonPayload.dest_vpc.subnetwork_name:*``).

Terms are ANDed. ``NOT`` inverts a term.

WHAT IS NOT
------------
Everything else -- comparisons on other fields, the ``:substring`` form, arithmetic,
``has``/``matches``/``proto`` functions, parenthesised groups of terms -- is REFUSED with
the reason. The emulator answers about the flow logs it owns; it does not pretend to
answer a query language it does not implement.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

#: The fields a filter may compare. Anything else is refused.
_FIELDS = ("logName", "resource.type", "resource.labels.", "jsonPayload.")

#: The operators a term may use.
_EQUAL = "="
_NOT_EQUAL = "!="
_EXISTS = ":"


class FilterError(ValueError):
    """A filter this emulator does not publish -- refused, never ignored."""


@dataclass(frozen=True, slots=True)
class Term:
    """One comparison of a filter: a field, an operator and the values it is compared to."""

    field: str
    operator: str
    values: tuple[str, ...]
    negated: bool = False


def _tokenize(text: str) -> list[str]:
    """Split a filter into its tokens: words, quoted strings, operators and parentheses."""
    tokens: list[str] = []
    index = 0
    size = len(text)
    while index < size:
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if char == '"':
            cursor = index + 1
            buffer: list[str] = []
            while cursor < size and text[cursor] != '"':
                if text[cursor] == "\\" and cursor + 1 < size:
                    buffer.append(text[cursor + 1])
                    cursor += 2
                else:
                    buffer.append(text[cursor])
                    cursor += 1
            if cursor >= size:
                raise FilterError("unterminated string in filter")
            tokens.append('"' + "".join(buffer) + '"')
            index = cursor + 1
            continue
        if char in "()":
            tokens.append(char)
            index += 1
            continue
        if text.startswith("!=", index):
            tokens.append(_NOT_EQUAL)
            index += 2
            continue
        if char == "=":
            tokens.append(_EQUAL)
            index += 1
            continue
        if char == ":":
            tokens.append(_EXISTS)
            index += 1
            continue
        cursor = index
        while cursor < size and not text[cursor].isspace() and text[cursor] not in "()=!:":
            cursor += 1
        if cursor == index:
            raise FilterError(f"cannot read the filter at position {index}")
        tokens.append(text[index:cursor])
        index = cursor
    return tokens


def _unquote(token: str) -> str:
    """The value of a token: a quoted string without its quotes, or the bare word."""
    if len(token) >= 2 and token.startswith('"') and token.endswith('"'):
        return token[1:-1]
    return token


def _read_values(tokens: Sequence[str], start: int) -> tuple[tuple[str, ...], int]:
    """Read the value(s) of a term: one value, or a parenthesised OR-list."""
    if start < len(tokens) and tokens[start] == "(":
        cursor = start + 1
        values: list[str] = []
        while True:
            if cursor >= len(tokens):
                raise FilterError("unterminated value list in filter")
            if tokens[cursor] in {")", "OR"}:
                raise FilterError("a value list must hold at least one value")
            values.append(_unquote(tokens[cursor]))
            cursor += 1
            if cursor < len(tokens) and tokens[cursor] == "OR":
                cursor += 1
                continue
            if cursor < len(tokens) and tokens[cursor] == ")":
                return tuple(values), cursor + 1
            raise FilterError("a value list must separate its values with OR")
    if start >= len(tokens):
        raise FilterError("a term must compare the field with a value")
    return (_unquote(tokens[start]),), start + 1


def parse(text: str) -> tuple[Term, ...]:
    """Read a filter into its terms; raise :class:`FilterError` on anything unsupported."""
    tokens = _tokenize(text)
    terms: list[Term] = []
    cursor = 0
    while cursor < len(tokens):
        piece = tokens[cursor]
        if piece == "AND":
            cursor += 1
            continue
        negated = False
        if piece == "NOT":
            negated = True
            cursor += 1
            if cursor >= len(tokens):
                raise FilterError("NOT must be followed by a term")
            piece = tokens[cursor]
        if piece in {"(", ")", _EQUAL, _NOT_EQUAL, _EXISTS, "OR"}:
            raise FilterError(f"cannot read the filter term {piece!r}")
        field = piece
        cursor += 1
        if cursor >= len(tokens):
            raise FilterError(f"the term {field!r} has no operator")
        operator = tokens[cursor]
        if operator not in {_EQUAL, _NOT_EQUAL, _EXISTS}:
            raise FilterError(f"the operator {operator!r} is not published by this emulator")
        cursor += 1
        if operator == _EXISTS:
            if cursor >= len(tokens) or tokens[cursor] != "*":
                raise FilterError("only the 'field:*' (the field exists) form is published")
            values: tuple[str, ...] = ("*",)
            cursor += 1
        else:
            values, cursor = _read_values(tokens, cursor)
        if not any(field.startswith(prefix) for prefix in _FIELDS):
            raise FilterError(f"the field {field!r} is not published by this emulator")
        terms.append(Term(field=field, operator=operator, values=values, negated=negated))
    return tuple(terms)


def _lookup(payload: Mapping[str, Any], path: Sequence[str]) -> tuple[bool, Any]:
    """Read a dotted path out of a mapping; the flag says whether the path is there."""
    node: Any = payload
    for part in path:
        if not isinstance(node, Mapping) or part not in node:
            return False, None
        node = node[part]
    return True, node


def _value_of(entry: Mapping[str, Any], field: str) -> tuple[bool, Any]:
    """The value a filter term reads out of an entry, and whether the field is there."""
    if field == "logName":
        return True, entry.get("logName")
    if field == "resource.type":
        resource = entry.get("resource")
        return True, resource.get("type") if isinstance(resource, Mapping) else None
    if field.startswith("resource.labels."):
        resource = entry.get("resource")
        labels = resource.get("labels") if isinstance(resource, Mapping) else None
        if not isinstance(labels, Mapping):
            return False, None
        return _lookup(labels, field[len("resource.labels.") :].split("."))
    if field.startswith("jsonPayload."):
        payload = entry.get("jsonPayload")
        if not isinstance(payload, Mapping):
            return False, None
        return _lookup(payload, field[len("jsonPayload.") :].split("."))
    raise FilterError(f"the field {field!r} is not published by this emulator")


def _equal(actual: Any, literal: str) -> bool:
    """Whether a payload value equals the literal a filter compares it with."""
    if isinstance(actual, bool):
        return str(actual).lower() == literal.lower()
    if isinstance(actual, (int, float)):
        try:
            return float(actual) == float(literal)
        except ValueError:
            return str(actual) == literal
    return str(actual) == literal


def _matches_term(entry: Mapping[str, Any], term: Term) -> bool:
    """Whether one entry satisfies one term."""
    found, actual = _value_of(entry, term.field)
    if term.operator == _EXISTS:
        result = found
    elif term.operator == _EQUAL:
        result = found and any(_equal(actual, value) for value in term.values)
    else:
        # ``!=`` compares a field that IS there: a field that is absent is not a value
        # that differs (which is why the official page pairs it with ``NOT field:*``).
        result = found and all(not _equal(actual, value) for value in term.values)
    return not result if term.negated else result


def matches(entry: Mapping[str, Any], terms: Sequence[Term]) -> bool:
    """Whether an entry satisfies every term of the filter."""
    return all(_matches_term(entry, term) for term in terms)
