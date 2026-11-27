"""抽样质检、复检快照与发布闸的回归测试。"""
from __future__ import annotations

from app.pipeline.release_flow import ReleaseFlow


def _segments(prefix: str, count: int) -> list[dict]:
    return [
        {
            "segment_id": f"{prefix}-S{i}",
            "ms_range": f"{(i - 1) * 1000}-{i * 1000}",
            "text": f"{prefix} 第{i}段错字",
        }
        for i in range(1, count + 1)
    ]


def test_failed_qc_creates_full_recheck_list_and_blocks_version():
    flow = ReleaseFlow()
    flow.register_manuscript("V1", task_id="T1", segments=_segments("V1", 20))
    report = flow.submit_qc_report(
        task_id="T1",
        version_id="V1",
        sample_id="QC-V1",
        segment_count=20,
        error_count=4,
        failed_segments=[
            {"segment_id": f"V1-S{i}", "ms_range": f"{(i - 1) * 1000}-{i * 1000}"}
            for i in range(1, 5)
        ],
    )

    assert report["status"] == "不通过"
    todos = flow.list_recheck_todos(sample_id="QC-V1")
    assert len(todos) == 4
    ok, reason, block = flow.check_publish("V1")
    assert not ok
    assert block is not None
    assert "V1" in reason
    assert "V1-S1" in reason


def test_publish_uses_frozen_rechecked_body_and_blocks_latest_drift():
    flow = ReleaseFlow()
    flow.register_manuscript("V1", task_id="T1", segments=_segments("V1", 20))
    flow.submit_qc_report(
        task_id="T1", version_id="V1", sample_id="QC-V1",
        segment_count=20, error_count=4,
        failed_segments=[{"segment_id": f"V1-S{i}"} for i in range(1, 5)],
    )
    for i in range(1, 5):
        flow.link_correction(
            correction_id=f"C{i}", version_id="V1", segment_id=f"V1-S{i}",
            original=f"V1 第{i}段错字", corrected=f"V1 第{i}段正字",
        )
    ok, _, _ = flow.complete_recheck(sample_id="QC-V1")
    assert ok

    ok, _, request = flow.create_publish_request("V1")
    assert ok and request is not None
    request_id = request["request_id"]
    reviewed_hash = request["taken_content_hash"]

    late = flow.link_correction(
        correction_id="C-LATE", version_id="V1", segment_id="V1-S1",
        original="V1 第1段正字", corrected="V1 第1段最新确认改字",
    )
    assert late is not None and late["id"].startswith("RCTD-DRIFT")

    old = flow.get_manuscript("V1", reviewed_hash)
    latest = flow.get_manuscript("V1")
    assert old and latest and old["content_hash"] != latest["content_hash"]

    ok, message, _ = flow.confirm_publish(request_id, take="reviewed")
    assert ok, message
    ok, message, _ = flow.confirm_publish(request_id, take="latest")
    assert not ok and "新稿" in message
    assert len(flow.list_recheck_todos(version_id="V1")) == 1


def test_v2_pass_does_not_close_v1_and_same_correction_is_idempotent():
    flow = ReleaseFlow()
    flow.submit_qc_report(version_id="V1", sample_id="QC1", segment_count=20, error_count=4)
    flow.submit_qc_report(version_id="V2", sample_id="QC2", segment_count=20, error_count=0)

    assert flow.check_publish("V1")[0] is False
    assert flow.check_publish("V2")[0] is True
    assert len(flow.list_recheck_todos(version_id="V1")) == 4

    created1, order1 = flow.remember_correction(
        idempotency_key="same", correction_id="DUP1", version_id="V1",
        ms_range="0-1000", original="a", corrected="b",
    )
    created2, order2 = flow.remember_correction(
        idempotency_key="same", correction_id="DUP2", version_id="V1",
        ms_range="0-1000", original="a", corrected="b",
    )
    assert created1 is True
    assert created2 is False
    assert order1["idempotency_key"] == order2["idempotency_key"]
    assert flow.count_correction_orders("V1") == 1
