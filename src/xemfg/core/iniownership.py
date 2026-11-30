"""Own helper-written OptiScaler keys without taking over values the user chose.

This is the pure foundation for scoped FG spoof settings. It does not choose a vendor recipe and
does not read or write files; callers pass INI text and proposed keys, then persist the returned
records themselves.

Ownership rules:

* a key is adopted only when it is missing or its value is `auto`;
* an existing explicit value that merely equals the proposal is left as the user's, never adopted;
* a different existing value is a conflict, left untouched;
* an adopted key may be updated on later transitions only while its current value still matches the
  helper's last write; an observed user edit or deletion releases ownership and is reported as a
  conflict, so that stale record can never restore over the user later;
* restoring returns the first pre-management value, or removes the key when it was missing, and
  only when the current value still matches the last helper write.

Unobservable case: if a user edits a value away and back again without any helper call seeing the
divergence, the value is indistinguishable from an untouched helper write. Callers must persist the
records returned by every apply/restore, because released records are no longer safe to restore.

Key and section names are matched case-insensitively. The first recorded value and the last helper
write keep their original spelling so an `Auto` or missing value is restored exactly as it was.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace

from .ini import Change, Ini, Removal


def _norm(section: str, key: str) -> tuple[str, str]:
    return section.strip().casefold(), key.strip().casefold()


def _same(a: str | None, b: str | None) -> bool:
    if a is None or b is None:
        return a is b
    return a.strip().casefold() == b.strip().casefold()


def _is_auto(value: str | None) -> bool:
    return value is not None and value.strip().casefold() == "auto"


def _label(section: str, key: str) -> str:
    return f"[{section}] {key}"


@dataclass(frozen=True)
class OwnedKey:
    """One key the helper wrote, with the value it found first and the value it wrote last."""

    section: str
    key: str
    original: str | None  # exact first pre-management value; None means the key was missing
    last_write: str  # exact value of the helper's most recent write


@dataclass(frozen=True)
class OwnershipResult:
    """New INI text plus the records and diagnostics an operation needs to persist or report."""

    text: str
    records: tuple[OwnedKey, ...] = ()
    edits: tuple[Change | Removal, ...] = ()
    conflicts: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    adopted: tuple[str, ...] = ()
    released: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.edits)


def apply_spoof_keys(text: str, proposed: Mapping[str, Mapping[str, str]],
                     records: Iterable[OwnedKey] = ()) -> OwnershipResult:
    """Write only missing, `auto`, or still-helper-owned keys from an explicit proposal.

    `proposed` is the same section -> key -> value shape as `ini.plan_edit`. The caller decides
    which keys belong to the active route; this helper only manages them.
    """
    ini = Ini(text)
    owned = {_norm(r.section, r.key): r for r in records}
    edits: list[Change | Removal] = []
    conflicts: list[str] = []
    notes: list[str] = []
    adopted: list[str] = []
    released: list[str] = []

    for section, values in proposed.items():
        for key, value in values.items():
            name = _norm(section, key)
            current = ini.get(section, key)
            label = _label(section, key)
            known = owned.get(name)
            if known is not None:
                if not _same(current, known.last_write):
                    conflicts.append(f"{label}: helper wrote {known.last_write!r}, current is "
                                     f"{current!r}; ownership released and value left unchanged")
                    released.append(label)
                    del owned[name]
                    continue
                # Still exactly what the helper wrote: a repeated transition may update it.
                change = ini.set(section, key, value)
                if change:
                    edits.append(change)
                    owned[name] = replace(known, last_write=value)
                else:
                    notes.append(f"{label} already has the helper value {known.last_write!r}")
                continue
            if current is None or _is_auto(current):
                change = ini.set(section, key, value)
                if change:
                    edits.append(change)
                    owned[name] = OwnedKey(section, key, current, value)
                    adopted.append(label)
                else:
                    notes.append(f"{label} already has the proposed value {value!r}; not adopted")
                continue
            if _same(current, value):
                notes.append(f"{label} is already {current!r}; kept as the user's value, not owned")
            else:
                conflicts.append(f"{label}: current {current!r} differs from proposed {value!r}; "
                                 "kept as the user's value")

    return OwnershipResult(ini.text(), tuple(owned.values()), tuple(edits), tuple(conflicts),
                           tuple(notes), tuple(adopted), tuple(released))


def restore_spoof_keys(text: str, records: Iterable[OwnedKey]) -> OwnershipResult:
    """Put back or remove helper-owned keys, but only where the last helper write is still current."""
    ini = Ini(text)
    edits: list[Change | Removal] = []
    conflicts: list[str] = []
    notes: list[str] = []
    released: list[str] = []

    for record in records:
        label = _label(record.section, record.key)
        current = ini.get(record.section, record.key)
        if not _same(current, record.last_write):
            conflicts.append(f"{label}: helper wrote {record.last_write!r}, current is {current!r}; "
                             "ownership released and value left unchanged")
            released.append(label)
            continue
        if record.original is None:
            removal = ini.remove(record.section, record.key)
            if removal is None:
                notes.append(f"{label} was already absent")
            else:
                edits.append(removal)
        else:
            change = ini.set(record.section, record.key, record.original)
            if change:
                edits.append(change)
        released.append(label)

    return OwnershipResult(ini.text(), (), tuple(edits), tuple(conflicts),
                           tuple(notes), released=tuple(released))
