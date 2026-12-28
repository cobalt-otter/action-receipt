"""Replay a bounded synthetic action manifest and reconcile its local ledger."""

from dataclasses import dataclass
import json
import os
import re
import sched
import stat
from typing import Callable, Literal, NoReturn, Optional, Protocol, TypedDict, Union, cast


_MAX_BYTES = 64 * 1024
_MAX_EVENTS = 256
_MAX_TIME = 1_000_000
_MAX_COUNT = 2**63 - 1
_MANIFEST_FIELDS = frozenset({"version", "key", "policy", "evidence", "expected", "events"})
_EVENT_FIELDS = frozenset({"at", "type", "attempt"})
_EVENT_TYPES = ("request", "commit", "lost", "ack", "cancel")
_OBSERVATION_DETAILS = {
    "request": "Request issued",
    "lost": "No response observed",
    "ack": "Response observed",
    "cancel": "Cancellation signaled",
}
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# Require at least two characters so a Windows drive letter is not a URI scheme.
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]+:")


EventType = Literal["request", "commit", "lost", "ack", "cancel"]


class Event(TypedDict):
    at: int
    type: EventType
    attempt: str


class Manifest(TypedDict):
    version: Literal[1]
    key: str
    policy: Literal["keyed", "append"]
    evidence: Literal["complete", "unavailable"]
    expected: Literal[0, 1]
    events: list[Event]


class TimelineRow(Event):
    detail: str


class Receipt(TypedDict):
    key: str
    verdict: Literal["PASS", "FAIL", "UNKNOWN"]
    outcome: Literal["zero", "one", "multiple", "unknown"]
    recorded_effects: Optional[int]
    expected: Literal[0, 1]
    timeline: list[TimelineRow]


class EvidenceUnavailable(Exception):
    """The adapter could not obtain an authoritative settled ledger count."""


class Ledger(Protocol):
    """Fresh, local synthetic ledger supplied by trusted Python code."""

    def commit(self, key: str, attempt: str) -> None:
        ...

    def count(self, key: str) -> int:
        """Return the settled count or raise EvidenceUnavailable if it is unattainable."""
        ...


class _MemoryLedger:
    def __init__(self, policy: str) -> None:
        self._keyed = policy == "keyed"
        self._effects: set[tuple[str, str]] = set()

    def commit(self, key: str, attempt: str) -> None:
        effect_id = "" if self._keyed else attempt
        self._effects.add((key, effect_id))

    def count(self, key: str) -> int:
        return sum(effect_key == key for effect_key, _ in self._effects)


@dataclass
class _Attempt:
    saw_commit: bool = False
    canceled: bool = False
    saw_response: bool = False


@dataclass(frozen=True)
class _Step:
    at: int
    kind: EventType
    attempt: str
    detail: str
    writes: bool


@dataclass(frozen=True)
class _Scenario:
    key: str
    policy: str
    evidence_complete: bool
    expected: Literal[0, 1]
    steps: tuple[_Step, ...]


def _exact_fields(value: object, fields: frozenset[str], location: str) -> dict:
    if type(value) is not dict:
        raise ValueError(f"{location} must be a JSON object")
    if len(value) > len(fields) or any(type(name) is not str or name not in fields for name in value):
        raise ValueError(f"{location} contains an unknown field")
    missing = fields.difference(value)
    if missing:
        raise ValueError(f"{location} is missing fields: {', '.join(sorted(missing))}")
    return value


def _identifier(value: object, location: str) -> str:
    if type(value) is not str or not _IDENTIFIER.fullmatch(value):
        raise ValueError(
            f"{location} must be a 1-64 character ASCII identifier beginning with a letter "
            "or digit and containing only letters, digits, dots, underscores, and hyphens"
        )
    return value


def _advance_attempt(
    kind: EventType,
    attempt_id: str,
    attempts: dict[str, _Attempt],
    location: str,
) -> tuple[str, bool]:
    """Determine the replay step and validate before the ledger can be touched."""
    attempt = attempts.get(attempt_id)
    if kind == "request":
        if attempt is not None:
            raise ValueError(f"{location} repeats attempt {attempt_id!r}, already requested")
        attempts[attempt_id] = _Attempt()
        return _OBSERVATION_DETAILS[kind], False

    if attempt is None:
        raise ValueError(f"{location} has {kind} without a request for {attempt_id!r}")

    if kind == "commit":
        if attempt.saw_commit:
            raise ValueError(f"{location} has already seen a commit for {attempt_id!r}")
        attempt.saw_commit = True
        if attempt.canceled:
            return "Write suppressed after cancellation", False
        return "Write sent to the synthetic ledger", True

    if kind == "cancel":
        if attempt.canceled:
            raise ValueError(f"{location} repeats cancellation for {attempt_id!r}, already canceled")
        attempt.canceled = True
        if attempt.saw_commit:
            return "Cancellation signaled after the commit attempt", False
        return "Cancellation signaled before any commit attempt", False

    if attempt.saw_response:
        raise ValueError(f"{location} has an already observed response state for {attempt_id!r}")
    attempt.saw_response = True
    return _OBSERVATION_DETAILS[kind], False


def _prepare(obj: object) -> _Scenario:
    raw = _exact_fields(obj, _MANIFEST_FIELDS, "manifest")
    if type(raw["version"]) is not int or raw["version"] != 1:
        raise ValueError("version must be integer 1")
    key = _identifier(raw["key"], "key")
    policy = raw["policy"]
    if type(policy) is not str or policy not in ("keyed", "append"):
        raise ValueError("policy must be 'keyed' or 'append'")
    evidence = raw["evidence"]
    if type(evidence) is not str or evidence not in ("complete", "unavailable"):
        raise ValueError("evidence must be 'complete' or 'unavailable'")
    evidence_complete = evidence == "complete"
    expected = raw["expected"]
    if type(expected) is not int or expected not in (0, 1):
        raise ValueError("expected must be integer 0 or 1")
    events = raw["events"]
    if type(events) is not list or not 1 <= len(events) <= _MAX_EVENTS:
        raise ValueError(f"events must be an array of 1-{_MAX_EVENTS} entries")

    attempts: dict[str, _Attempt] = {}
    steps: list[_Step] = []
    previous_time = 0
    for index, item in enumerate(events):
        location = f"events[{index}]"
        event = _exact_fields(item, _EVENT_FIELDS, location)
        at = event["at"]
        if type(at) is not int or not 0 <= at <= _MAX_TIME:
            raise ValueError(f"{location}.at must be an integer from 0 to {_MAX_TIME}")
        if at < previous_time:
            raise ValueError(f"{location}.at must not precede the previous event")
        previous_time = at
        kind = event["type"]
        if type(kind) is not str or kind not in _EVENT_TYPES:
            raise ValueError(f"{location}.type must be one of: {', '.join(_EVENT_TYPES)}")
        attempt_id = _identifier(event["attempt"], f"{location}.attempt")
        detail, writes = _advance_attempt(kind, attempt_id, attempts, location)
        steps.append(_Step(at, kind, attempt_id, detail, writes))

    if evidence_complete:
        for attempt_id, attempt in attempts.items():
            if not (attempt.saw_commit or attempt.canceled):
                raise ValueError(
                    f"attempt {attempt_id!r} is unsettled. Complete evidence requires "
                    "a commit or cancellation for every request"
                )
    return _Scenario(key, policy, evidence_complete, cast(Literal[0, 1], expected), tuple(steps))


def _bound_json_depth(text: str) -> None:
    """Limit parser nesting before decoding. The schema needs three levels."""
    depth = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "{[":
            depth += 1
            if depth > 3:
                raise ValueError("manifest JSON is nested more than three levels")
        elif char in "}]":
            depth -= 1


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result: dict[str, object] = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("manifest JSON contains a duplicate object field")
        result[name] = value
    return result


def _bounded_integer(token: str) -> int:
    if len(token) > len(str(_MAX_TIME)) + 1:
        raise ValueError("manifest JSON integer exceeds the supported range")
    return int(token)


def _reject_constant(token: str) -> NoReturn:
    raise ValueError(f"{token} is not a valid JSON number")


def parse_manifest_bytes(data: bytes) -> Manifest:
    """Parse and validate a UTF-8 JSON manifest no larger than 64 KiB."""
    if type(data) is not bytes:
        raise ValueError("manifest data must be bytes")
    if len(data) > _MAX_BYTES:
        raise ValueError(f"manifest may contain at most {_MAX_BYTES} bytes (64 KiB)")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("manifest is not valid UTF-8") from exc
    _bound_json_depth(text)
    try:
        raw = json.loads(
            text,
            object_pairs_hook=_unique_object,
            parse_int=_bounded_integer,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"invalid manifest JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc
    _prepare(raw)
    return cast(Manifest, raw)


def _open_regular_file(path: str, flags: int) -> int:
    try:
        before = os.lstat(path)
    except OSError as exc:
        raise ValueError(f"manifest path cannot be inspected ({exc.strerror or 'I/O error'})") from exc
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        raise ValueError("manifest path must name a regular file (symlinks are not allowed)")
    open_flags = flags | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, open_flags)
    except OSError:
        raise
    try:
        after = os.fstat(fd)
        if not stat.S_ISREG(after.st_mode) or not os.path.samestat(before, after):
            raise ValueError("manifest regular file changed while it was being opened")
    except BaseException:
        os.close(fd)
        raise
    return fd


def load_manifest(path: Union[str, os.PathLike[str]]) -> Manifest:
    """Read and validate a local regular file through a bounded read."""
    try:
        name = os.fspath(path)
    except TypeError as exc:
        raise ValueError("manifest path must name a local file") from exc
    if (
        type(name) is not str
        or not name
        or "\0" in name
        or "://" in name
        or _SCHEME.match(name)
        or name.startswith(("\\\\", "//"))
    ):
        raise ValueError("manifest path must name a local file")
    try:
        with open(name, "rb", opener=_open_regular_file) as stream:
            data = stream.read(_MAX_BYTES + 1)
    except OSError as exc:
        raise ValueError(f"cannot read manifest file ({exc.strerror or 'I/O error'})") from exc
    return parse_manifest_bytes(data)


def _read_count(ledger: Ledger, key: str) -> Optional[int]:
    try:
        count = ledger.count(key)
    except EvidenceUnavailable:
        return None
    if type(count) is not int or not 0 <= count <= _MAX_COUNT:
        raise ValueError(f"ledger count must be an integer from 0 to {_MAX_COUNT}")
    return count


def run_manifest(
    obj: object, *, ledger_factory: Optional[Callable[[str], Ledger]] = None
) -> Receipt:
    """Replay the validated schedule and count from the settled synthetic ledger.

    An EvidenceUnavailable exception from count() produces a redacted UNKNOWN receipt.
    Exceptions from commit() and other count() errors propagate to the caller.
    """
    scenario = _prepare(obj)
    factory = _MemoryLedger if ledger_factory is None else ledger_factory
    ledger = factory(scenario.policy)
    now = 0
    replayed: list[tuple[int, _Step]] = []

    def clock() -> int:
        return now

    def advance(delay: int) -> None:
        nonlocal now
        now += delay

    def replay(step: _Step) -> None:
        if step.writes:
            ledger.commit(scenario.key, step.attempt)
        replayed.append((now, step))

    scheduler = sched.scheduler(clock, advance)
    for index, step in enumerate(scenario.steps):
        scheduler.enterabs(step.at, index, replay, argument=(step,))
    scheduler.run()

    count = _read_count(ledger, scenario.key) if scenario.evidence_complete else None
    timeline: list[TimelineRow] = []
    for at, step in replayed:
        detail = step.detail if count is not None else _OBSERVATION_DETAILS.get(step.kind)
        if detail is not None:
            timeline.append({"at": at, "type": step.kind, "attempt": step.attempt, "detail": detail})

    result: Receipt = {
        "key": scenario.key,
        "expected": scenario.expected,
        "verdict": "UNKNOWN",
        "outcome": "unknown",
        "recorded_effects": count,
        "timeline": timeline,
    }
    if count is not None:
        if count == 0:
            result["outcome"] = "zero"
        elif count == 1:
            result["outcome"] = "one"
        else:
            result["outcome"] = "multiple"
        result["verdict"] = "PASS" if count == scenario.expected else "FAIL"
    return result
