"""Read versioned, dated rules and retain their provenance."""

from dataclasses import dataclass, field
from datetime import date
from functools import cache, lru_cache
from pathlib import Path
from typing import Any, cast

import yaml

VERIFIED = "VERIFIED"
UNVERIFIED = "NEEDS VERIFICATION"
ASSUMPTION = "ASSUMPTION"


@cache
def _model_defaults(filename: str, key: str) -> dict[str, object]:
    path = Path(__file__).resolve().parents[1] / "rules" / filename
    with path.open(encoding="utf-8") as stream:
        data = yaml.safe_load(stream)
    entries = data["assumptions"] if "assumptions" in data else data["rules"]
    return cast(dict[str, object], entries[key]["value"])


_CALENDAR = _model_defaults("model_defaults.yaml", "model.calendar")
FINANCIAL_YEAR_START_MONTH = cast(int, _CALENDAR["financial_year_start_month"])
FINANCIAL_YEAR_END_MONTH = (FINANCIAL_YEAR_START_MONTH - 2) % 12 + 1
ANNUAL_INFLATION_STEP_MONTH = cast(int, _CALENDAR["annual_inflation_step_month"])


def _as_date(value: Any) -> date | None:
    if value is None:
        return None
    return value if isinstance(value, date) else date.fromisoformat(value)


@dataclass(frozen=True)
class RuleEntry:
    key: str
    value: Any
    effective_from: date
    effective_to: date | None
    source_url: str | None
    last_verified: date | None
    status: str
    note: str
    version: str


@dataclass(frozen=True)
class RuleBook:
    version: str
    entries: tuple[RuleEntry, ...]
    _by_key: dict[str, tuple[RuleEntry, ...]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        index: dict[str, list[RuleEntry]] = {}
        for entry in self.entries:
            index.setdefault(entry.key, []).append(entry)
        object.__setattr__(self, "_by_key", {key: tuple(entries) for key, entries in index.items()})

    @property
    def warnings(self) -> tuple[str, ...]:
        return tuple(
            f"{UNVERIFIED}: {entry.key} — {entry.note}"
            for entry in self.entries
            if entry.status == UNVERIFIED
        )

    @property
    def latest_verified(self) -> date | None:
        return max((e.last_verified for e in self.entries if e.last_verified), default=None)

    def resolve(self, key: str, on: date) -> RuleEntry | None:
        return _resolve(self._by_key.get(key, ()), on)

    def get(self, key: str, on: date, default: Any = None) -> Any:
        entry = self.resolve(key, on)
        if entry is None or entry.status == UNVERIFIED:
            return default
        return entry.value

    def lookup_warning(self, key: str, on: date) -> str | None:
        entry = self.resolve(key, on)
        if entry is None:
            return f"{UNVERIFIED}: no dated rule for {key} on {on.isoformat()}."
        if entry.status == UNVERIFIED:
            return f"{UNVERIFIED}: {key} — {entry.note}"
        return None


def _resolve(entries: tuple[RuleEntry, ...], on: date) -> RuleEntry | None:
    return max(
        (
            entry for entry in entries
            if entry.effective_from <= on
            and (entry.effective_to is None or on <= entry.effective_to)
        ),
        key=lambda entry: entry.effective_from,
        default=None,
    )


def _make_entry(key: str, raw: Any, version: str, *, assumption: bool = False) -> RuleEntry:
    if assumption:
        status = ASSUMPTION
    else:
        raw_status = raw["status"]
        status = {"verified": VERIFIED, "NEEDS_VERIFICATION": UNVERIFIED}.get(raw_status, raw_status)
    source = raw["source_url"]
    verified = _as_date(raw["last_verified"])
    start = _as_date(raw["effective_from"])
    end = _as_date(raw.get("effective_to"))
    if status not in {VERIFIED, UNVERIFIED, ASSUMPTION}:
        raise ValueError(f"Unknown rule status for {key}: {status}")
    if start is None or (end is not None and end < start):
        raise ValueError(f"Invalid date interval for {key}")
    if status == VERIFIED and (not source or not source.startswith("https://") or not verified):
        raise ValueError(f"Verified rule {key} must have an HTTPS source and verification date")
    return RuleEntry(key, raw["value"], start, end, source, verified, status,
                     raw.get("note", ""), version)


@lru_cache(maxsize=1)
def _default_rules() -> RuleBook:
    return _load_directory(Path(__file__).resolve().parents[1] / "rules")


def load_rules(directory: Path | None = None) -> RuleBook:
    return _default_rules() if directory is None else _load_directory(directory)


def _load_directory(directory: Path) -> RuleBook:
    entries: list[RuleEntry] = []
    versions: list[str] = []
    seen: set[tuple[str, date]] = set()
    for file in sorted(directory.glob("*.yaml")):
        with file.open(encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
        version = str(data["version"])
        versions.append(f"{file.stem}/{version}")
        for group in ("assumptions", "rules"):
            for key, entries_for_key in data.get(group, {}).items():
                items = entries_for_key if isinstance(entries_for_key, list) else [entries_for_key]
                for item in items:
                    entry = _make_entry(key, item, version, assumption=group == "assumptions")
                    identity = (entry.key, entry.effective_from)
                    if identity in seen:
                        raise ValueError(f"Duplicate rule {entry.key} on {entry.effective_from}")
                    seen.add(identity)
                    entries.append(entry)
    if not entries:
        raise ValueError(f"No rules found in {directory}")
    return RuleBook("; ".join(versions), tuple(entries))
