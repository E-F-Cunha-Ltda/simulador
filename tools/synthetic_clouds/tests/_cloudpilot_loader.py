"""Load READ-ONLY CloudPilot code by path for the consumer-contract tests.

CloudPilot (``CLOUDPILOT_ROOT``, default ``D:\\Projetos\\cloudpilot-deploy``) is never
edited, and nothing is written there: ``sys.dont_write_bytecode`` is switched on before
any import, so no ``__pycache__`` appears in its tree. A test that needs it skips when
the checkout is absent.

Two loading modes, named in each test docstring:

* **real code** -- the module is executed from its file. ``parser.py`` imports only
  pandas / structlog / stdlib at the top, and ``schemas/cur_ingestion.py`` only pydantic,
  so both load without the ``app`` package. ``s3_reader.py`` imports
  ``app.services.providers.aws.client.AWSClient`` (boto3) for a type annotation only: the
  loader stubs that single module in ``sys.modules`` while the file executes and removes
  the stub afterwards, so the code under test is still the CloudPilot's own.
* **pinned fixture** -- for code that needs ``app.*`` / boto3 / sqlalchemy. The test copies
  the names the consumer reads, cites ``file:line`` in its docstring, and a drift test
  greps the live file (via :func:`line_contains`) so a change on the CloudPilot side
  fails here instead of silently invalidating the pin.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import types
from collections.abc import Iterator
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from types import ModuleType

import pytest

sys.dont_write_bytecode = True

CLOUDPILOT_ROOT = Path(os.environ.get("CLOUDPILOT_ROOT", r"D:\Projetos\cloudpilot-deploy"))
BACKEND_APP = CLOUDPILOT_ROOT / "backend" / "app"


def require_cloudpilot() -> None:
    """Skip the calling test when the CloudPilot checkout is not present."""
    if not BACKEND_APP.is_dir():
        pytest.skip(f"CLOUDPILOT_ROOT ausente: {CLOUDPILOT_ROOT}")


@cache
def _read_lines(rel: str) -> tuple[str, ...]:
    target = CLOUDPILOT_ROOT / rel
    return tuple(target.read_text(encoding="utf-8", errors="replace").splitlines())


def cloudpilot_text(rel: str) -> tuple[str, ...]:
    """Lines of a CloudPilot file (``backend/app/...``), read only."""
    require_cloudpilot()
    target = CLOUDPILOT_ROOT / rel
    if not target.is_file():
        pytest.fail(f"{rel} nao existe em {CLOUDPILOT_ROOT}")
    return _read_lines(rel)


def line_contains(rel: str, line: int, needle: str) -> bool:
    """True when ``rel:line`` of CloudPilot contains ``needle`` (drift check for pins)."""
    lines = cloudpilot_text(rel)
    return line <= len(lines) and needle in lines[line - 1]


def file_contains(rel: str, needle: str) -> bool:
    """True when the CloudPilot file contains ``needle`` anywhere (drift check for pins)."""
    return any(needle in line for line in cloudpilot_text(rel))


def _exec_from_path(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:  # pragma: no cover - defensive
        raise RuntimeError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def load_real(name: str, rel: str) -> ModuleType:
    """Execute a CloudPilot module by path (real code, no ``app`` import allowed)."""
    require_cloudpilot()
    path = CLOUDPILOT_ROOT / rel
    if not path.is_file():
        pytest.skip(f"{rel} ausente em {CLOUDPILOT_ROOT}")
    return _exec_from_path(name, path)


@contextmanager
def _stubbed_modules(stubs: dict[str, dict[str, object]]) -> Iterator[None]:
    """Insert throw-away modules for imports the code under test only annotates with."""
    saved = {key: sys.modules.get(key) for key in stubs}
    try:
        for key, attrs in stubs.items():
            stub = types.ModuleType(key)
            for attr, value in attrs.items():
                setattr(stub, attr, value)
            sys.modules[key] = stub
        yield
    finally:
        for key, old in saved.items():
            if old is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = old


def load_s3_reader() -> ModuleType:
    """``cur_ingestion/s3_reader.py`` executed for real, with only ``AWSClient`` stubbed."""
    require_cloudpilot()
    path = BACKEND_APP / "services" / "cur_ingestion" / "s3_reader.py"
    if not path.is_file():
        pytest.skip(f"s3_reader.py ausente em {CLOUDPILOT_ROOT}")
    stubs: dict[str, dict[str, object]] = {
        "app": {},
        "app.services": {},
        "app.services.providers": {},
        "app.services.providers.aws": {},
        "app.services.providers.aws.client": {"AWSClient": object},
    }
    with _stubbed_modules(stubs):
        return _exec_from_path("cloudpilot_s3_reader", path)


def load_cur_parser() -> ModuleType:
    """``cur_ingestion/parser.py`` executed for real (pandas/structlog only)."""
    return load_real("cloudpilot_cur_parser", "backend/app/services/cur_ingestion/parser.py")


def load_cur_schemas() -> ModuleType:
    """``schemas/cur_ingestion.py`` executed for real (pydantic only)."""
    return load_real("cloudpilot_cur_schemas", "backend/app/schemas/cur_ingestion.py")
