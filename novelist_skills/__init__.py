"""Source-tree compatibility shim for novelist_skills."""

from __future__ import annotations

from pathlib import Path

_pkg_path = Path(__file__).resolve().parent.parent / 'packages/novelist-skills/src/novelist_skills'
__path__ = [str(_pkg_path)]
__file__ = str(_pkg_path / "__init__.py")
_code = compile((_pkg_path / "__init__.py").read_text(encoding="utf-8"), __file__, "exec")
exec(_code, globals(), globals())
