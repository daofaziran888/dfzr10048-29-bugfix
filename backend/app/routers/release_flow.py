"""发布闸、复检待办和正文快照的语义接口。

通用 CRUD 接口仍保留；这里额外提供可直接定位稿件/申请的只读与续办入口。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Query

from app.services.release_flow import release_flow
from app.services.sample_qc import SampleQcService
from app.services.transcript_version import TranscriptVersionService
from app.store import store

router = APIRouter(prefix="/api", tags=["发布复检联动"])
qc_service = SampleQcService()
version_service = TranscriptVersionService()


@router.get("/recheck-todos")
def all_recheck_todos(
    task_id: str | None = None,
    version_id: str | None = None,
    status: str | None = None,
    sample_id: str | None = None,
    report_id: str | None = None,
) -> dict[str, Any]:
    items = qc_service.list_recheck_todos(
        task_id=task_id,
        version_id=version_id,
        status=status,
        sample_id=sample_id,
        report_id=report_id,
    )
    return {"items": items, "total": len(items)}


@router.get("/sample_qc/recheck-todos")
def module_recheck_todos(
    task_id: str | None = None,
    version_id: str | None = None,
    status: str | None = None,
    sample_id: str | None = None,
    report_id: str | None = None,
) -> dict[str, Any]:
    return all_recheck_todos(task_id, version_id, status, sample_id, report_id)


@router.post("/recheck-todos/{todo_id}/pass")
def pass_recheck_todo(
    todo_id: str, payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    ok, message, data = release_flow.complete_recheck(todo_id=todo_id, **payload)
    if ok:
        todo = release_flow.todos.get(todo_id)
        sample_id = (todo or {}).get("sample_id")
        report_id = (todo or {}).get("report_id")
        report = next((r for r in release_flow.reports if r.get("report_id") == report_id), None)
        if sample_id and report and report.get("status") == "已通过":
            row = next((r for r in store.rows("sample_qc") if r.get("样本编号") == sample_id), None)
            if row is not None:
                row["status"] = "已通过"
                row["pending"] = False
                row["abnormal"] = False
                row["质检结论"] = "复检通过"
    return {"ok": ok, "message": message, "data": data}


@router.get("/release/board")
def release_board(version_id: str | None = None, task_id: str | None = None) -> dict[str, Any]:
    ok = True
    reason = None
    block = None
    if version_id:
        ok, reason, block = release_flow.check_publish(version_id, task_id=task_id)
    return {
        "ok": True,
        "can_publish": ok,
        "message": reason,
        "block": block,
        "requests": release_flow.list_requests(version_id, task_id),
        "todos": release_flow.list_recheck_todos(version_id=version_id, task_id=task_id),
    }


@router.get("/release/requests")
def list_release_requests(version_id: str | None = None, task_id: str | None = None) -> dict[str, Any]:
    items = release_flow.list_requests(version_id, task_id)
    return {"items": items, "total": len(items)}


@router.post("/release/requests")
def create_release_request(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    entry, message, data = version_service.create_publish_request(
        payload.get("version_id") or payload.get("version"), payload,
    )
    return {"ok": entry is not None, "message": message, "entry": entry, "data": data}


@router.post("/release/requests/{request_id}/confirm")
def confirm_release_request(
    request_id: str, payload: dict[str, Any] = Body(default_factory=dict),
) -> dict[str, Any]:
    ok, message, data = release_flow.confirm_publish(request_id, **payload)
    entry = None
    if data and data.get("request", {}).get("version_id"):
        row = version_service._find_entry(data["request"]["version_id"])
        if row is not None and ok:
            row["status"] = "已生效"
            row["pending"] = False
            row["发布确认状态"] = "已发布"
        entry = row
    return {"ok": ok, "message": message, "entry": entry, "data": data}


@router.get("/release/manuscripts/{version_id}/content")
def release_manuscript_content(
    version_id: str, content_hash: str | None = Query(default=None),
) -> dict[str, Any]:
    content = version_service.get_content(version_id, content_hash)
    if content is None:
        return {"ok": False, "message": f"稿件 {version_id} 不存在或尚未保存正文"}
    return {"ok": True, "item": content}


@router.get("/release/requests/{request_id}/reviewed-content")
def reviewed_content(request_id: str) -> dict[str, Any]:
    request = release_flow.requests.get(request_id)
    if request is None:
        return {"ok": False, "message": f"发布申请 {request_id} 不存在"}
    content = version_service.get_content(
        request.get("reviewed_version_id") or request.get("version_id"),
        request.get("reviewed_content_hash") or request.get("taken_content_hash"),
    )
    return {"ok": content is not None, "item": content, "request": request}


@router.get("/transcript_version/by-code/{version_code}/content")
def version_content_by_code(version_code: str, content_hash: str | None = None) -> dict[str, Any]:
    content = version_service.get_content(version_code, content_hash)
    return {"ok": content is not None, "item": content}


@router.get("/transcript_version/{entry_id}/content")
def version_content(entry_id: str, content_hash: str | None = None) -> dict[str, Any]:
    content = version_service.get_content(entry_id, content_hash)
    return {"ok": content is not None, "item": content}
