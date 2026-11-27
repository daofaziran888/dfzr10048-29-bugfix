"""纠错回路回填领域服务。

同一业务纠错编号或同一幂等键重送时只返回/创建一张单；确认合入后通知发布闸生成
新的正文指纹与必要的新稿复检待办，避免未复检改字进入发布稿。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.release_flow import release_flow
from app.store import store


class CorrectionLoopService(BaseModuleService):
    MODULE = "correction_loop"
    ENTITY = "纠错单"
    OPERATION_TERM = "回填"
    LIST_FIELDS = ["纠错编号", "关联版本", "纠错范围毫秒", "原文本", "纠正文本", "纠错来源", "是否触发重算", "纠错时间"]
    REQUIRED_FIELDS = ["纠错编号", "关联版本", "纠错范围毫秒"]
    STATUS_ORDER = ["已登记", "处理中", "已合入", "已拒绝"]
    ACTION_RULES = {"启动处理": "处理中", "合入版本": "已合入", "拒绝纠错": "已拒绝"}
    NEGATIVE_ACTIONS = ["拒绝纠错"]

    CONFIRM_ACTIONS = {"合入版本", "确认更正", "确认纠错", "纠错完成", "确认已更正"}

    def _find_existing(
        self,
        correction_id: str | None = None,
        idempotency_key: str | None = None,
        version_id: str | None = None,
        ms_range: str | None = None,
        original: str | None = None,
        corrected: str | None = None,
    ) -> dict[str, Any] | None:
        rows = store.rows(self.MODULE)
        if correction_id:
            for row in rows:
                if row.get("纠错编号") == correction_id:
                    return row
        if idempotency_key:
            for row in rows:
                if row.get("幂等键") == idempotency_key:
                    return row
        if version_id and ms_range:
            for row in rows:
                if (
                    row.get("关联版本") == version_id
                    and row.get("纠错范围毫秒") == ms_range
                    and (not original or row.get("原文本") == original)
                    and (not corrected or row.get("纠正文本") == corrected)
                    and row.get("status") != "已拒绝"
                ):
                    return row
        return None

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        correction_id = str(values.get("纠错编号") or "").strip()
        idem = str(values.get("幂等键") or values.get("idempotency_key") or "").strip() or None
        version_id = str(values.get("关联版本") or values.get("version_id") or "").strip() or None
        ms_range = str(values.get("纠错范围毫秒") or "").strip() or None
        original = str(values.get("原文本") or "").strip() or None
        corrected = str(values.get("纠正文本") or "").strip() or None
        existing = self._find_existing(correction_id, idem, version_id, ms_range, original, corrected)
        if existing is not None:
            return existing, []
        entry, missing = super().create_entry(values)
        if missing or entry is None:
            return None, missing
        for key in ("幂等键", "segment_id", "关联分段", "content_hash", "正文指纹", "idempotency_key"):
            if values.get(key) is not None:
                entry[key] = values[key]
        key = idem or correction_id or f"{version_id}|{ms_range}|{original}|{corrected}"
        entry["幂等键"] = key
        release_flow.remember_correction(
            correction_id=correction_id,
            idempotency_key=key,
            version_id=version_id,
            segment_id=values.get("segment_id") or values.get("关联分段"),
            ms_range=ms_range,
            original=original,
            corrected=corrected,
        )
        return entry, []

    def create_entry_with_message(
        self, values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, list[str], str | None]:
        correction_id = str(values.get("纠错编号") or "").strip()
        idem = str(values.get("幂等键") or values.get("idempotency_key") or "").strip() or None
        before = len(store.rows(self.MODULE))
        entry, missing = self.create_entry(values)
        if missing or entry is None:
            return entry, missing, None
        duplicate = len(store.rows(self.MODULE)) == before
        if duplicate:
            return entry, [], f"同一纠错重送仍只保留纠错单 {entry.get('纠错编号')}，未重复建单"
        return entry, [], f"纠错单 {entry.get('纠错编号')} 已登记"

    def register_correction(
        self,
        correction_id: str,
        version_id: str,
        ms_range: str,
        original: str,
        corrected: str,
        source: str,
        trigger_recompute: bool,
        idempotency_key: str | None = None,
        segment_id: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """登记纠错单；相同编号/幂等键/业务内容重送时返回原单。"""
        existing = self._find_existing(
            correction_id, idempotency_key, version_id, ms_range, original, corrected,
        )
        if existing is not None:
            release_flow.remember_correction(
                correction_id=correction_id,
                idempotency_key=idempotency_key or existing.get("幂等键"),
                version_id=version_id,
                segment_id=segment_id or existing.get("segment_id") or existing.get("关联分段"),
                ms_range=ms_range,
                original=original,
                corrected=corrected,
            )
            return existing, f"纠错单 {correction_id} 已存在；同一纠错重送不重复建单"

        rows = store.rows(self.MODULE)
        key = idempotency_key or correction_id
        entry = {
            "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
            "纠错编号": correction_id, "关联版本": version_id,
            "纠错范围毫秒": ms_range, "原文本": original,
            "纠正文本": corrected, "纠错来源": source,
            "是否触发重算": "是" if trigger_recompute else "否",
            "纠错时间": "2026-11-01",
            "status": "已登记", "pending": True, "abnormal": False,
            "幂等键": key,
            "segment_id": segment_id,
        }
        rows.append(entry)
        release_flow.remember_correction(
            correction_id=correction_id,
            idempotency_key=key,
            version_id=version_id,
            segment_id=segment_id,
            ms_range=ms_range,
            original=original,
            corrected=corrected,
        )
        return entry, f"纠错单 {correction_id} 已登记"

    def resubmit_correction(
        self,
        correction_id: str | None = None,
        version_id: str | None = None,
        ms_range: str = "",
        original: str = "",
        corrected: str = "",
        source: str = "人工纠错",
        trigger_recompute: bool = True,
        idempotency_key: str | None = None,
        segment_id: str | None = None,
        **kwargs: Any,
    ) -> tuple[dict[str, Any] | None, str]:
        """用显式幂等键或同一业务内容重送纠错；永远最多一张单。"""
        correction_id = correction_id or kwargs.get("纠错编号") or kwargs.get("correction_id")
        version_id = version_id or kwargs.get("关联版本") or kwargs.get("version_id")
        ms_range = ms_range or kwargs.get("ms_range") or kwargs.get("纠错范围毫秒") or ""
        original = original or kwargs.get("original") or kwargs.get("原文本") or ""
        corrected = corrected or kwargs.get("corrected") or kwargs.get("纠正文本") or ""
        source = kwargs.get("source") or kwargs.get("纠错来源") or source
        segment_id = segment_id or kwargs.get("segment_id") or kwargs.get("关联分段")
        if "trigger_recompute" in kwargs:
            trigger_recompute = bool(kwargs["trigger_recompute"])

        existing = self._find_existing(
            correction_id, idempotency_key, version_id, ms_range, original, corrected,
        )
        if existing is not None:
            return existing, f"同一纠错重送只保留一张单：{existing.get('纠错编号')}"
        if not correction_id:
            correction_id = idempotency_key or f"CRLP-IDEM-{len(store.rows(self.MODULE)) + 1:04d}"
        return self.register_correction(
            str(correction_id), str(version_id), str(ms_range), str(original),
            str(corrected), str(source), trigger_recompute, idempotency_key, segment_id,
        )

    resubmit = resubmit_correction

    def confirm_correction(
        self, correction_id: str, context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        row = next((r for r in store.rows(self.MODULE) if r.get("纠错编号") == correction_id), None)
        if row is None:
            return None, f"纠错单 {correction_id} 不存在"
        return self.run_action(int(row["id"]), "确认更正", context)

    def run_action(
        self, entry_id: int, action: str, context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.CONFIRM_ACTIONS:
            return super().run_action(entry_id, action, context)

        already_merged = entry.get("status") == "已合入" and entry.get("已应用确认") is True
        entry["status"] = "已合入"
        entry["pending"] = False
        entry["abnormal"] = False
        if already_merged:
            return entry, f"纠错单 {entry.get('纠错编号')} 已合入，不重复应用或建单"

        ctx = context or {}
        version_id = ctx.get("version_id") or entry.get("关联版本")
        segment_id = ctx.get("segment_id") or entry.get("segment_id") or entry.get("关联分段")
        result = release_flow.link_correction(
            correction_id=entry.get("纠错编号"),
            idempotency_key=entry.get("幂等键"),
            version_id=version_id,
            task_id=ctx.get("task_id") or ctx.get("关联任务"),
            segment_id=segment_id,
            ms_range=entry.get("纠错范围毫秒"),
            original=entry.get("原文本"),
            corrected=entry.get("纠正文本"),
        )
        entry["已应用确认"] = True
        if result and result.get("content_hash"):
            entry["正文指纹"] = result.get("content_hash")
        if result and result.get("id", "").startswith("RCTD-DRIFT"):
            entry["新稿复检待办"] = result.get("id")
            return entry, (
                f"纠错单 {entry.get('纠错编号')} 已确认并生成新稿指纹；"
                f"新稿复检待办 {result.get('id')} 未通过前不能按最新稿发布，"
                "但发布申请冻结的已复检稿仍可确认发出"
            )
        return entry, f"纠错单 {entry.get('纠错编号')} 已合入并同步复检待办"

    def check_triggers_recompute(self, version_id: str) -> list[dict[str, Any]]:
        """获取指定版本中触发重算的纠错单。"""
        rows = store.rows(self.MODULE)
        return [
            r for r in rows
            if r.get("关联版本") == version_id
            and r.get("是否触发重算") == "是"
            and r.get("status") == "已合入"
        ]

    def get_by_version(self, version_id: str) -> list[dict[str, Any]]:
        """获取指定版本的所有纠错单。"""
        rows = store.rows(self.MODULE)
        return [r for r in rows if r.get("关联版本") == version_id]

    def count_pending(self) -> int:
        """统计待处理的纠错单数量。"""
        rows = store.rows(self.MODULE)
        return sum(1 for r in rows if r.get("status") == "已登记")
