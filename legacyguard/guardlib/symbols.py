"""Compatibility module (M1): parsing moved to the Python language adapter (`lang/python.py`), and Symbol/Call to
`lang/base.py`. Existing callers keep using these names; they always mean Python."""
from __future__ import annotations

import lang  # noqa: F401 - registers the Python adapter
from lang.base import Call, Symbol, sha  # noqa: F401
from lang.python import extract, has_errors, parse, text  # noqa: F401
