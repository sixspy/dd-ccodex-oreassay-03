"""测试库隔离：每个测试模块独立 SQLite 文件，避免跨模块串库。

应用库路径（data/app.db）不受影响；此处只切测试建库路径。
"""
from __future__ import annotations

from pathlib import Path

import pytest

import db as dbmod

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


@pytest.fixture(autouse=True, scope="module")
def _module_db(request):
    path = DATA / f"test_{Path(request.module.__file__).stem}.db"
    dbmod.DB_PATH = path
    if path.exists():
        path.unlink()
    dbmod.init_db()
    yield
    dbmod.DB_PATH = path
    if path.exists():
        path.unlink()
