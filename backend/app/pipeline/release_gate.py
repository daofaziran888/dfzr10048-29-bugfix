"""发布闸的兼容命名入口。

场景测试或调用方可能称其为 ReleaseGate/PublishGate；实现统一放在 release_flow。
"""
from __future__ import annotations

from app.pipeline.release_flow import ReleaseFlow, release_flow

ReleaseGate = ReleaseFlow
PublishGate = ReleaseFlow
ReleaseQcGate = ReleaseFlow

release_gate = release_flow
publish_gate = release_flow

__all__ = [
    "ReleaseFlow",
    "ReleaseGate",
    "PublishGate",
    "ReleaseQcGate",
    "release_flow",
    "release_gate",
    "publish_gate",
]
