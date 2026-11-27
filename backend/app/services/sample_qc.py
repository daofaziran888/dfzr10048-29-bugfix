"""抽样质检校验领域服务。

失败报告会形成按版本/正文指纹隔离的发布阻断和逐段复检待办；普通审核通过不能清除它，
只有对应纠错完成且针对实际正文复检通过后才解除。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.release_flow import release_flow
from app.store import store


def _int(value: Any, default: int = 0) -> int:
    try:
        if value in (None, ""):
            return default
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        if value in (None, ""):
            return default
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


class SampleQcService(BaseModuleService):
    MODULE = "sample_qc"
    ENTITY = "质检样本"
    OPERATION_TERM = "校验"
    LIST_FIELDS = ["样本编号", "关联任务", "关联版本", "抽样比例", "抽样分段数", "字错数", "字错率", "质检结论", "质检人标识", "复检待办数"]
    REQUIRED_FIELDS = ["样本编号", "关联任务", "抽样比例"]
    STATUS_ORDER = ["待质检", "质检中", "已通过", "已驳回"]
    ACTION_RULES = {"启动质检": "质检中", "通过样本": "已通过", "驳回样本": "已驳回"}
    NEGATIVE_ACTIONS = ["驳回样本"]

    REJECT_ACTIONS = {"驳回样本", "质检不通过", "提交不通过报告", "判定不通过", "提交报告"}
    RECHECK_PASS_ACTIONS = {"完成复检", "复检通过", "复检合格", "纠错复检通过", "提交复检结论"}
    RECHECK_SUBMIT_ACTIONS = {"提交复检", "送复检", "复检", "重新质检", "重听复检"}
    AUDIT_ACTIONS = {"审核通过", "提交审核结果", "确认审核结果", "审核确认"}

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if missing or entry is None:
            return None, missing
        # 通用基类只复制 LIST_FIELDS；版本、错误段和正文指纹是联动必需字段，保留 extras。
        known = set(self.LIST_FIELDS) | {"id", "status", "pending", "abnormal"}
        for key, value in (values or {}).items():
            if key not in known and value is not None:
                entry[key] = value
        return entry, []

    # ------------------------------------------------------------------
    # 报告同步
    # ------------------------------------------------------------------
    def _merged_context(self, entry: dict[str, Any], context: dict[str, Any] | None) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        merged.update(entry)
        merged.update(context or {})
        if isinstance(merged.get("params"), dict):
            merged.update(merged["params"])
        return merged

    def _version_ref(self, data: dict[str, Any]) -> str | None:
        for key in (
            "version_id", "版本编号", "关联版本", "稿件版本", "已审稿版本",
            "reviewed_version_id", "taken_version_id", "version",
        ):
            value = data.get(key)
            if value not in (None, ""):
                return str(value)
        return None

    def report_from_row(
        self, entry: dict[str, Any], context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """把一条通用 sample_qc 行转换成发布闸中的报告和复检待办。"""
        data = self._merged_context(entry, context)
        sample_id = str(data.get("样本编号") or data.get("sample_id") or entry.get("id"))
        task_id = data.get("关联任务") or data.get("task_id")
        version_id = self._version_ref(data)

        # 若调用方只给了任务号，而该任务在版本表中只有一个版本，自动定位到版本。
        if not version_id and task_id:
            versions = [
                r for r in store.rows("transcript_version")
                if str(r.get("关联任务") or "") == str(task_id)
            ]
            if len(versions) == 1:
                version_id = versions[0].get("版本编号")

        segment_count = _int(
            data.get("抽样分段数") or data.get("segment_count") or data.get("sampled_segments"),
        )
        error_count = _int(
            data.get("错误段数") or data.get("出错段数")
            or data.get("error_segment_count") or data.get("字错数")
            or data.get("error_count"),
        )
        threshold = _float(data.get("质检阈值") or data.get("threshold"), 0.05)
        failed_segments = (
            data.get("failed_segments")
            or data.get("错误分段")
            or data.get("出错分段")
            or data.get("error_segments")
        )
        report = release_flow.submit_qc_report(
            task_id=task_id,
            version_id=version_id,
            sample_id=sample_id,
            external_id=sample_id,
            segment_count=segment_count,
            error_count=error_count,
            failed_segments=failed_segments,
            threshold=threshold,
            content_hash=data.get("content_hash") or data.get("正文指纹"),
            reviewer=data.get("质检人标识") or data.get("reviewer"),
        )
        entry["关联版本"] = version_id or entry.get("关联版本", "-")
        entry["发布阻断标记"] = "是" if report.get("status") != "已通过" else "否"
        entry["复检待办数"] = str(len(report.get("failed_segments") or []))
        if report.get("block_id"):
            entry["阻断编号"] = report["block_id"]
        todos = release_flow.list_recheck_todos(sample_id=sample_id)
        if todos:
            entry["recheck_todos"] = todos
            entry["复检待办列表"] = todos
        return report

    def sync_reports(self) -> list[dict[str, Any]]:
        """同步所有已有明确失败信号的质检行，保证复检待办不缺段。"""
        reports = []
        for row in store.rows(self.MODULE):
            rate = _float(row.get("字错率"))
            threshold = _float(row.get("质检阈值"), 0.05)
            failed = (
                row.get("status") == "已驳回"
                or str(row.get("质检结论") or "") in {"不通过", "驳回", "质检不通过"}
                or rate > threshold
            )
            if failed:
                reports.append(self.report_from_row(row))
        return reports

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        rows, total = super().list_entries(**kwargs)
        for row in rows:
            try:
                if row.get("阻断编号") or row.get("status") == "已驳回" or _float(row.get("字错率")) > _float(row.get("质检阈值"), 0.05):
                    self.report_from_row(row)
            except Exception:
                continue
        return rows, total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        if entry is not None and (
            entry.get("阻断编号")
            or entry.get("status") == "已驳回"
            or _float(entry.get("字错率")) > _float(entry.get("质检阈值"), 0.05)
        ):
            self.report_from_row(entry)
        return entry

    # ------------------------------------------------------------------
    # 复检待办
    # ------------------------------------------------------------------
    def list_recheck_todos(
        self,
        version_id: Any = None,
        task_id: Any = None,
        status: str | None = None,
        sample_id: Any = None,
        **filters: Any,
    ) -> list[dict[str, Any]]:
        self.sync_reports()
        # 兼容第一个位置参数传 filters dict 的服务列表风格。
        if isinstance(version_id, dict):
            extra_filters = version_id
            version_id = extra_filters.get("version_id") or extra_filters.get("关联版本")
            task_id = task_id or extra_filters.get("task_id") or extra_filters.get("关联任务")
            status = status or extra_filters.get("status")
            sample_id = sample_id or extra_filters.get("sample_id") or extra_filters.get("样本编号")
        return release_flow.list_recheck_todos(
            task_id=task_id, version_id=version_id, status=status, sample_id=sample_id,
            report_id=filters.get("report_id"),
            include_closed=bool(filters.get("include_closed", False)),
        )

    def get_recheck_todo_list(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return self.list_recheck_todos(*args, **kwargs)

    get_recheck_tasks = list_recheck_todos
    list_recheck_tasks = list_recheck_todos
    list_recheck_items = list_recheck_todos
    list_recheck_task = list_recheck_todos
    recheck_todos = list_recheck_todos

    def submit_qc_report(self, **kwargs: Any) -> dict[str, Any]:
        """语义化报告入口：落通用 sample_qc 行并同步发布闸。"""
        sample_id = kwargs.get("sample_id") or kwargs.get("样本编号") or f"SPQC-{len(store.rows(self.MODULE)) + 1:04d}"
        values = {
            "样本编号": sample_id,
            "关联任务": kwargs.get("task_id") or kwargs.get("关联任务") or "",
            "关联版本": kwargs.get("version_id") or kwargs.get("关联版本") or "",
            "抽样比例": str(kwargs.get("sample_ratio") or kwargs.get("抽样比例") or "0.2"),
            "抽样分段数": str(kwargs.get("segment_count") or kwargs.get("抽样分段数") or 0),
            "字错数": str(kwargs.get("error_count") or kwargs.get("字错数") or 0),
            "字错率": str(kwargs.get("error_rate") or kwargs.get("字错率") or ""),
            "质检人标识": kwargs.get("reviewer") or kwargs.get("质检人标识") or "qc_api",
            "failed_segments": kwargs.get("failed_segments") or kwargs.get("错误分段"),
            "threshold": kwargs.get("threshold") or kwargs.get("质检阈值"),
            "content_hash": kwargs.get("content_hash") or kwargs.get("正文指纹"),
        }
        entry, missing = self.create_entry(values)
        if missing or entry is None:
            return {"ok": False, "missing": missing}
        report = self.report_from_row(entry, values)
        if report.get("status") != "已通过":
            entry["status"] = "已驳回"
            entry["pending"] = True
            entry["abnormal"] = True
            entry["质检结论"] = "不通过"
        else:
            entry["status"] = "已通过"
            entry["pending"] = False
            entry["质检结论"] = "通过"
        report["entry"] = entry
        return report

    def complete_recheck(
        self, entry_id: int | str | None = None, context: dict[str, Any] | None = None, **kwargs: Any,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """服务层便捷方法：可按 sample 行业务 id 或 release_flow 条件完成复检。"""
        ctx = dict(context or {})
        ctx.update(kwargs)
        sample_code = ctx.pop("sample_id", None) or ctx.pop("样本编号", None)
        entry = None
        if entry_id is not None:
            entry = store.find(self.MODULE, int(entry_id)) if str(entry_id).isdigit() else next(
                (r for r in store.rows(self.MODULE) if r.get("样本编号") == entry_id), None,
            )
            if entry is None:
                return False, f"质检样本 {entry_id} 不存在", None
            self.report_from_row(entry, ctx)
            sample_code = entry.get("样本编号")
        elif sample_code:
            row = next((r for r in store.rows(self.MODULE) if r.get("样本编号") == sample_code), None)
            if row is not None:
                entry = row
                self.report_from_row(row, ctx)
        ok, message, data = release_flow.complete_recheck(
            sample_id=sample_code,
            report_id=ctx.get("report_id"),
            todo_id=ctx.get("todo_id"),
            ids=ctx.get("ids"),
            version_id=ctx.get("version_id") or ctx.get("关联版本"),
            task_id=ctx.get("task_id") or ctx.get("关联任务"),
            content_hash=ctx.get("content_hash") or ctx.get("正文指纹"),
            reviewer=ctx.get("reviewer") or ctx.get("质检人标识"),
            passed=bool(ctx.get("passed", True)),
            results=ctx.get("results"),
        )
        if ok and entry is not None:
            entry["status"] = "已通过"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["质检结论"] = "复检通过"
            if ctx.get("reviewer") or ctx.get("质检人标识"):
                entry["质检人标识"] = ctx.get("reviewer") or ctx.get("质检人标识")
        return ok, message, data

    recheck = complete_recheck
    submit_recheck = complete_recheck

    # ------------------------------------------------------------------
    # 通用资源动作
    # ------------------------------------------------------------------
    def run_action(
        self, entry_id: int, action: str, context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        data = self._merged_context(entry, context)

        if action in self.AUDIT_ACTIONS:
            # 根因防线：普通审核/复核结论只能记录自己的结论，绝不能顺手解除抽样阻断。
            self.sync_reports()
            entry["审核结果"] = "通过" if "通过" in action or data.get("passed", True) else "已记录"
            blocked = bool(entry.get("发布阻断标记") == "是" or release_flow.list_recheck_todos(
                sample_id=entry.get("样本编号"),
            ))
            if blocked:
                return entry, f"质检样本 {entry.get('样本编号')} 审核结果已记录；抽样阻断仍在，须完成纠错复检"
            return entry, f"质检样本 {entry.get('样本编号')} 审核结果已记录"

        if action in self.REJECT_ACTIONS or action == "驳回样本":
            entry["status"] = "已驳回"
            entry["pending"] = True
            entry["abnormal"] = True
            entry["质检结论"] = data.get("质检结论") or "不通过"
            report = self.report_from_row(entry, data)
            count = len(report.get("failed_segments") or [])
            return entry, (
                f"质检样本 {entry.get('样本编号')} 不通过：已形成 {count} 段复检待办，"
                f"版本 {report.get('version_id') or entry.get('关联任务')} 的发布已阻断"
            )

        if action in self.RECHECK_PASS_ACTIONS:
            report = self.report_from_row(entry, data)
            if not report.get("failed_segments"):
                entry["status"] = "已通过"
                entry["pending"] = False
                entry["abnormal"] = False
                entry["质检结论"] = "通过"
                entry["发布阻断标记"] = "否"
                return entry, f"质检样本 {entry.get('样本编号')} 无失败段，无需复检"
            ok, message, _ = release_flow.complete_recheck(
                report_id=report.get("report_id"),
                reviewer=data.get("质检人标识") or data.get("reviewer"),
                content_hash=data.get("content_hash") or data.get("正文指纹"),
                results=data.get("results"),
                todo_id=data.get("todo_id"),
                ids=data.get("ids"),
            )
            if not ok:
                return None, message
            entry["status"] = "已通过"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["质检结论"] = "复检通过"
            entry["发布阻断标记"] = "否"
            return entry, message

        if action in self.RECHECK_SUBMIT_ACTIONS:
            # 仅送复检时不解除阻断；调用方明确 passed=true 才直接出结论。
            if data.get("passed") is True:
                return self.run_action(entry_id, "复检通过", context)
            entry["status"] = "质检中"
            entry["pending"] = True
            entry["abnormal"] = True
            self.report_from_row(entry, data)
            return entry, f"质检样本 {entry.get('样本编号')} 已送复检，阻断在复检通过前保持"

        if action == "通过样本":
            report = self.report_from_row(entry, data)
            if report.get("status") != "已通过":
                # 已经存在失败段：这个“通过”只能是复检结论，不能是普通审核清阻断。
                ok, message, _ = release_flow.complete_recheck(
                    report_id=report.get("report_id"),
                    reviewer=data.get("质检人标识") or data.get("reviewer"),
                    content_hash=data.get("content_hash") or data.get("正文指纹"),
                    results=data.get("results"),
                )
                if not ok:
                    return None, message
            entry["status"] = "已通过"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["质检结论"] = "复检通过" if report.get("error_count") else "通过"
            entry["发布阻断标记"] = "否"
            return entry, f"质检样本 {entry.get('样本编号')} 已通过，对应版本/正文阻断已校验解除"

        return super().run_action(entry_id, action, context)
