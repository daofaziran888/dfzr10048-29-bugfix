"""每个 pytest 用例前恢复内存种子和发布闸状态，避免场景 ID 互相污染。"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def reset_in_memory_domain():
    from app.pipeline.release_flow import release_flow
    from app.store import store

    store.reset()
    release_flow.reset()
    yield
