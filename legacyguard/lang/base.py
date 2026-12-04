"""M1 (research plan v1 §5.1): language-neutral types and the adapter interface. Symbol and Call moved here from
guardlib/symbols.py unchanged; guardlib.symbols re-exports them."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


def sha(value: str | bytes) -> str:
    return hashlib.sha256(value.encode() if isinstance(value, str) else value).hexdigest()[:16]


@dataclass
class Symbol:
    qualname: str
    kind: str  # function | method | class
    line_start: int
    line_end: int
    signature: str
    signature_hash: str
    body_hash: str
    decorators: list[str] = field(default_factory=list)
    params: list[dict] = field(default_factory=list)
    node_text: str = ""
    # Sprint 7.2a: the decorators' text, apart from the signature hash. Adding @cache or @require_token changes what a
    # call does, but not what callers must pass, so it must not read as "signature changed" (stale-caller findings).
    decorators_hash: str = ""

    @property
    def name(self) -> str:
        return self.qualname.rsplit(".", 1)[-1]

    @property
    def public(self) -> bool:
        return not self.name.startswith("_")


@dataclass
class Call:
    caller: str | None
    called_name: str
    line: int


@dataclass
class RunnerSpec:
    """How target code of a language is run. M1 only describes the Python worker; TS and Go (M5, M6) fill more."""
    name: str
    entry: str
    stdlib_only: bool = True
    needs_build: bool = False


@dataclass
class TestPlan:
    """How a language's affected tests are chosen and run (Tier 1). A description only in M1."""
    __test__ = False  # not a pytest test class
    framework: str
    selector: str


@runtime_checkable
class LanguageAdapter(Protocol):
    name: str
    extensions: tuple[str, ...]

    def symbols(self, source: str | bytes) -> tuple[list[Symbol], list[Call]]:
        """All definitions and call sites in a file; works on code that does not fully parse."""

    def has_errors(self, source: str | bytes) -> bool:
        """True when the file does not parse cleanly."""

    def changed_targets(self, rel: str, before: str | None, after: str | None) -> list:
        """Functions whose code changed, as runner.diff.Target objects (the symbol diff plus changed statements)."""

    def guard_chain(self, source: str, start: int, missed: list, executed: list | None = None) -> list[dict]:
        """For each unreached statement range, the conditions that must hold for it to run (runner.feedback shape)."""

    def insert_probes(self, source: str, lines: list[int]) -> tuple[str, dict] | None:
        """Source with line probes and the probe-id map, or None when the runner traces lines itself."""

    def mutants(self, source: str, start: int, gate: list[list[int]], limit: int, module_source: str | None = None) -> list:
        """Planted bugs in the gated lines (runner.mutants shape)."""

    def runner(self) -> RunnerSpec:
        """How code of this language is run."""

    def affected_tests(self, root: str, rel: str) -> TestPlan | None:
        """How tests affected by an edit of rel are found and run, or None."""
