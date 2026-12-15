"""M1 (research plan v1 §5.1): language adapters, looked up by file extension. Python is registered on import;
TypeScript (M5) and Go (M6) register the same way."""
from __future__ import annotations

import os

from lang.base import LanguageAdapter

_BY_NAME: dict[str, LanguageAdapter] = {}
_BY_EXT: dict[str, str] = {}


def register(adapter: LanguageAdapter, replace: bool = False) -> None:
    """Add an adapter. An extension already claimed by another adapter is refused unless replace=True."""
    exts = tuple(e.lower() for e in adapter.extensions)
    if not replace:
        for ext in exts:
            owner = _BY_EXT.get(ext)
            if owner is not None and owner != adapter.name:
                raise ValueError(f"extension {ext} is already handled by the {owner} adapter")
        if adapter.name in _BY_NAME and _BY_NAME[adapter.name] is not adapter:
            raise ValueError(f"an adapter named {adapter.name} is already registered")
    if adapter.name in _BY_NAME:
        unregister(adapter.name)
    _BY_NAME[adapter.name] = adapter
    for ext in exts:
        _BY_EXT[ext] = adapter.name  # with replace=True this takes the extension from its old owner


def unregister(name: str) -> LanguageAdapter | None:
    adapter = _BY_NAME.pop(name, None)
    for ext in [e for e, n in _BY_EXT.items() if n == name]:
        del _BY_EXT[ext]
    return adapter


def get(name: str) -> LanguageAdapter | None:
    return _BY_NAME.get(name)


def for_path(path: str | None) -> LanguageAdapter | None:
    """The adapter for a file, by its extension (case-insensitive), or None."""
    if not path:
        return None
    name = _BY_EXT.get(os.path.splitext(str(path))[1].lower())
    return _BY_NAME.get(name) if name else None


def names() -> list[str]:
    return sorted(_BY_NAME)


from lang.python import PythonAdapter  # noqa: E402

register(PythonAdapter())

try:  # M5: optional until the guard's venv has the grammars (hooks fail open)
    from lang.typescript import adapters as _ts_adapters
    import tree_sitter_javascript  # noqa: F401
    import tree_sitter_typescript  # noqa: F401
    for _a in _ts_adapters():
        register(_a)
except ImportError:  # pragma: no cover - grammars not installed
    pass
