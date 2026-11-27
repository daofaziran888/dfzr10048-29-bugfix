"""发布/复检联动的纯领域流程。

这个模块不依赖 FastAPI，也不直接改通用 CRUD 表格，便于服务层、路由层和测试复用。
核心约束是：阻断必须按“版本 + 实际正文指纹”隔离；复检只解除它真正检验过的正文，
不能因为另一个版本通过、或一次普通审核通过而被顺带清除。
"""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from typing import Any


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def content_fingerprint(
    body: Any = None,
    segments: list[dict[str, Any]] | None = None,
    content: Any = None,
    content_hash: str | None = None,
) -> str | None:
    """计算实际取走正文的稳定指纹；没有正文时返回 None。"""
    if _text(content_hash):
        return _text(content_hash)
    source_body = body if body is not None else content
    if segments is not None:
        canonical = [
            {
                "segment_id": _text(item.get("segment_id") or item.get("分段编号")),
                "ms_range": _text(item.get("ms_range") or item.get("纠错范围毫秒") or item.get("时间范围")),
                "text": _text(item.get("text") or item.get("段内文本") or item.get("纠正文本")),
            }
            for item in segments
            if isinstance(item, dict)
        ]
        raw = json.dumps(canonical, ensure_ascii=False, sort_keys=True)
    elif source_body is not None and _text(source_body):
        raw = _text(source_body)
    else:
        return None
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ReleaseFlow:
    """保存版本稿件、质检阻断、复检待办、发布申请和幂等纠错单。"""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.manuscripts: dict[str, dict[str, Any]] = {}
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.aliases: dict[str, str] = {}
        self.reports: list[dict[str, Any]] = []
        self.reports_by_external: dict[str, str] = {}
        self.todos: dict[str, dict[str, Any]] = {}
        self.blocks: dict[str, dict[str, Any]] = {}
        self.correction_orders: dict[str, dict[str, Any]] = {}
        self.requests: dict[str, dict[str, Any]] = {}
        self.publications: list[dict[str, Any]] = []
        self._seq = 0

    def _next(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}-{self._seq:06d}"

    # ------------------------------------------------------------------
    # 稿件版本与正文快照
    # ------------------------------------------------------------------
    def _bind_alias(self, canonical: str, alias: Any) -> None:
        value = _text(alias)
        if not value:
            return
        self.aliases[value] = canonical
        self.aliases[value.casefold()] = canonical

    def resolve_version(self, version: Any, task_id: Any = None) -> str | None:
        value = _text(version)
        if not value:
            return None
        if value in self.manuscripts:
            return value
        if value in self.aliases:
            return self.aliases[value]
        folded = value.casefold()
        if folded in self.aliases:
            return self.aliases[folded]
        if _text(task_id):
            scoped = f"{_text(task_id)}::{value}"
            if scoped in self.aliases:
                return self.aliases[scoped]
            if scoped.casefold() in self.aliases:
                return self.aliases[scoped.casefold()]
        return None

    def register_manuscript(
        self,
        version_id: Any,
        task_id: Any = None,
        version_label: Any = None,
        body: Any = None,
        content: Any = None,
        segments: list[dict[str, Any]] | None = None,
        content_hash: str | None = None,
        parent_version_id: Any = None,
        **extra: Any,
    ) -> dict[str, Any]:
        """登记或更新当前稿件；旧正文指纹会进入不可变快照。"""
        canonical = _text(version_id) or self._next("VER")
        existing = self.manuscripts.get(canonical)
        fingerprint = content_fingerprint(body, segments, content, content_hash)
        if existing is None:
            manuscript = {
                "version_id": canonical,
                "版本编号": canonical,
                "task_id": _text(task_id),
                "关联任务": _text(task_id),
                "version_label": _text(version_label) or canonical,
                "版本号": _text(version_label) or canonical,
                "parent_version_id": _text(parent_version_id) or None,
                "body": body if body is not None else content,
                "content": content if content is not None else body,
                "segments": deepcopy(segments or []),
                "content_hash": fingerprint,
                "正文指纹": fingerprint,
                "revision": 1,
                "current": True,
            }
            manuscript.update(extra)
            self.manuscripts[canonical] = manuscript
            self._store_snapshot(manuscript)
        else:
            manuscript = existing
            if _text(task_id):
                manuscript["task_id"] = _text(task_id)
                manuscript["关联任务"] = _text(task_id)
            if _text(version_label):
                manuscript["version_label"] = _text(version_label)
                manuscript["版本号"] = _text(version_label)
            if fingerprint and fingerprint != manuscript.get("content_hash"):
                self._store_snapshot(manuscript)
                manuscript["body"] = body if body is not None else content
                manuscript["content"] = content if content is not None else body
                if segments is not None:
                    manuscript["segments"] = deepcopy(segments)
                manuscript["content_hash"] = fingerprint
                manuscript["正文指纹"] = fingerprint
                manuscript["revision"] = int(manuscript.get("revision", 1)) + 1
                self._store_snapshot(manuscript)
            elif fingerprint and not manuscript.get("content_hash"):
                manuscript["content_hash"] = fingerprint
                manuscript["正文指纹"] = fingerprint
            if parent_version_id:
                manuscript["parent_version_id"] = _text(parent_version_id)
        for alias in (
            canonical,
            version_label,
            manuscript.get("版本号"),
            extra.get("版本编号"),
            extra.get("aliases"),
        ):
            if isinstance(alias, (list, tuple, set)):
                for item in alias:
                    self._bind_alias(canonical, item)
            else:
                self._bind_alias(canonical, alias)
        if _text(task_id) and _text(version_label):
            self._bind_alias(canonical, f"{_text(task_id)}::{_text(version_label)}")
        return self.get_manuscript(canonical)  # type: ignore[return-value]

    def _store_snapshot(self, manuscript: dict[str, Any]) -> None:
        fingerprint = _text(manuscript.get("content_hash"))
        if not fingerprint:
            return
        self.snapshots[fingerprint] = deepcopy(manuscript)

    def get_manuscript(
        self, version: Any, content_hash: str | None = None, task_id: Any = None,
    ) -> dict[str, Any] | None:
        canonical = self.resolve_version(version, task_id) or _text(version)
        if content_hash and content_hash in self.snapshots:
            snap = self.snapshots[content_hash]
            if not canonical or snap.get("version_id") == canonical or canonical in self.aliases:
                return deepcopy(snap)
        manuscript = self.manuscripts.get(canonical)
        if manuscript is None:
            # 允许直接按快照指纹取稿。
            if content_hash and content_hash in self.snapshots:
                return deepcopy(self.snapshots[content_hash])
            return None
        if content_hash and _text(content_hash) != _text(manuscript.get("content_hash")):
            if content_hash in self.snapshots:
                return deepcopy(self.snapshots[content_hash])
        return deepcopy(manuscript)

    def get_content(self, version: Any, content_hash: str | None = None) -> dict[str, Any] | None:
        return self.get_manuscript(version, content_hash)

    def apply_correction(
        self,
        version: Any,
        *,
        segment_id: Any = None,
        ms_range: Any = None,
        original: Any = None,
        corrected: Any = None,
        task_id: Any = None,
        create_drift_todo: bool | None = None,
        **_: Any,
    ) -> dict[str, Any]:
        """把一条已确认纠错应用到当前稿，并保留改前快照。"""
        canonical = self.resolve_version(version, task_id) or _text(version)
        manuscript = self.manuscripts.get(canonical)
        if manuscript is None:
            manuscript = self.register_manuscript(
                canonical, task_id=task_id, version_label=canonical, segments=[],
            )
        old_hash = _text(manuscript.get("content_hash"))
        segments = deepcopy(manuscript.get("segments") or [])
        target = None
        for seg in segments:
            if segment_id and _text(seg.get("segment_id") or seg.get("分段编号")) == _text(segment_id):
                target = seg
                break
            if ms_range and _text(seg.get("ms_range") or seg.get("纠错范围毫秒")) == _text(ms_range):
                target = seg
                break
        if target is None and original:
            for seg in segments:
                text = _text(seg.get("text") or seg.get("段内文本"))
                if _text(original) and _text(original) in text:
                    target = seg
                    break
        if target is None:
            target = {
                "segment_id": _text(segment_id) or f"{canonical}-AUTO-{len(segments) + 1:02d}",
                "ms_range": _text(ms_range),
                "text": _text(corrected) or _text(original),
                "original_text": _text(original),
            }
            segments.append(target)
        else:
            text_key = "text" if "text" in target else "段内文本"
            current = _text(target.get(text_key))
            if original and _text(original) in current:
                target[text_key] = current.replace(_text(original), _text(corrected))
            elif corrected:
                target[text_key] = _text(corrected)
            target["corrected_text"] = _text(corrected)
        body = manuscript.get("body")
        if isinstance(body, str) and original and _text(original) in body:
            body = body.replace(_text(original), _text(corrected))
        updated = self.register_manuscript(
            canonical,
            task_id=manuscript.get("task_id"),
            version_label=manuscript.get("version_label"),
            body=body,
            segments=segments,
        )
        new_hash = updated["content_hash"]
        had_clearance = any(
            new_hash != h and h in self._passed_hashes_for_version(canonical)
            for h in [old_hash]
        ) or old_hash in self._passed_hashes_for_version(canonical)
        should_create_todo = had_clearance if create_drift_todo is None else create_drift_todo
        drift_todo = None
        if should_create_todo and new_hash != old_hash:
            drift_todo = self.create_drift_todo(
                canonical,
                task_id=updated.get("task_id"),
                content_hash=new_hash,
                segment_id=segment_id or target.get("segment_id"),
                ms_range=ms_range or target.get("ms_range"),
                original=original,
                corrected=corrected,
            )
        return {
            "ok": True,
            "version_id": canonical,
            "old_hash": old_hash,
            "new_hash": new_hash,
            "changed": new_hash != old_hash,
            "manuscript": updated,
            "drift_todo": drift_todo,
        }

    # ------------------------------------------------------------------
    # 质检报告、阻断与复检待办
    # ------------------------------------------------------------------
    def _passed_hashes_for_version(self, canonical: str) -> set[str]:
        result: set[str] = set()
        for report in self.reports:
            if report.get("version_id") == canonical and report.get("status") == "已通过":
                result.update(report.get("passed_hashes") or [])
        return result

    def submit_qc_report(
        self,
        *,
        task_id: Any = None,
        version_id: Any = None,
        sample_id: Any = None,
        external_id: Any = None,
        segment_count: Any = None,
        sampled_segments: Any = None,
        error_count: Any = None,
        error_segments: Any = None,
        failed_segments: list[Any] | None = None,
        threshold: float | None = 0.05,
        content_hash: str | None = None,
        reviewer: Any = None,
        **extra: Any,
    ) -> dict[str, Any]:
        external = _text(external_id or sample_id)
        if external and external in self.reports_by_external:
            return deepcopy(self.reports[self._report_index(external)])

        total = int(float(_first(segment_count, sampled_segments, extra.get("抽样分段数"), 0) or 0))
        errors = int(float(_first(error_count, extra.get("字错数"), extra.get("错误段数"), 0) or 0))
        threshold_value = 0.05 if threshold is None else float(threshold)
        rate = errors / total if total else 0.0
        explicit_failed = failed_segments if failed_segments is not None else error_segments
        failed_list = self._normalize_failed_segments(
            explicit_failed, errors, total, version_id or external or task_id,
        )
        blocked = bool(failed_list) or rate > threshold_value
        canonical_version = self.resolve_version(version_id, task_id) or _text(version_id) or None
        if canonical_version and content_hash is None:
            manuscript = self.get_manuscript(canonical_version, task_id=task_id)
            content_hash = manuscript.get("content_hash") if manuscript else None
        report_id = external or self._next("QC-RPT")
        report: dict[str, Any] = {
            "report_id": report_id,
            "sample_id": _text(sample_id) or report_id,
            "external_id": external or report_id,
            "task_id": _text(task_id) or None,
            "version_id": canonical_version,
            "segment_count": total,
            "sampled_segments": total,
            "error_count": errors,
            "error_rate": rate,
            "threshold": threshold_value,
            "failed_segments": failed_list,
            "content_hash": content_hash,
            "reviewer": _text(reviewer) or None,
            "status": "不通过" if blocked else "已通过",
            "passed_hashes": [] if blocked else ([content_hash] if content_hash else []),
        }
        report.update(extra)
        self.reports.append(report)
        if external:
            self.reports_by_external[external] = external

        if blocked:
            block = self._create_block(report)
            report["block_id"] = block["id"]
            for index, segment in enumerate(failed_list, start=1):
                todo_id = f"RCTD-{report_id}-{index:02d}"
                todo = {
                    "id": todo_id,
                    "todo_id": todo_id,
                    "report_id": report_id,
                    "sample_id": report["sample_id"],
                    "block_id": block["id"],
                    "task_id": report["task_id"],
                    "version_id": canonical_version,
                    "content_hash": content_hash,
                    "segment_id": segment.get("segment_id"),
                    "ms_range": segment.get("ms_range"),
                    "original_text": segment.get("original_text") or segment.get("excerpt"),
                    "excerpt": segment.get("excerpt") or segment.get("original_text"),
                    "corrected_text": None,
                    "correction_id": None,
                    "status": "待纠错",
                    "stage": "待纠错",
                    "recheck_hash": None,
                    "reviewer": None,
                }
                self.todos[todo_id] = todo
        return deepcopy(report)

    def _report_index(self, external: str) -> int:
        key = self.reports_by_external[external]
        for i, report in enumerate(self.reports):
            if report.get("report_id") == key or report.get("external_id") == key:
                return i
        return -1

    def _normalize_failed_segments(
        self, failed: Any, errors: int, total: int, prefix: Any,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if isinstance(failed, str):
            # 允许调用方传 JSON 或逗号分隔的段号。
            parsed: Any = None
            try:
                parsed = json.loads(failed)
            except Exception:
                parsed = None
            if parsed is not None:
                failed = parsed
            elif failed.strip().startswith("["):
                failed = []
            else:
                failed = [part.strip() for part in failed.split(",") if part.strip()]
        if isinstance(failed, (list, tuple)):
            for raw in failed:
                if isinstance(raw, dict):
                    item = dict(raw)
                    segment_id = _first(item.get("segment_id"), item.get("分段编号"), item.get("id"))
                    item["segment_id"] = _text(segment_id) or f"SEG-{len(items) + 1:02d}"
                    item["ms_range"] = _text(_first(item.get("ms_range"), item.get("msRange"), item.get("纠错范围毫秒"), item.get("时间范围")))
                    text = _first(item.get("excerpt"), item.get("original_text"), item.get("原文本"), item.get("段内文本"), item.get("text"))
                    item["excerpt"] = _text(text) or f"第 {len(items) + 1} 个出错段"
                    item["original_text"] = _text(_first(item.get("original_text"), item.get("原文本"))) or item["excerpt"]
                    items.append(item)
                else:
                    items.append({
                        "segment_id": _text(raw),
                        "ms_range": "",
                        "excerpt": f"出错段 {_text(raw)}",
                        "original_text": "",
                    })
        count = max(errors, len(items))
        while len(items) < count:
            index = len(items) + 1
            start = (index - 1) * 4000
            items.append({
                "segment_id": f"{_text(prefix) or 'QC'}-E{index:02d}",
                "ms_range": f"{start}-{start + 4000}",
                "excerpt": f"第{index}个出错抽样段正文",
                "original_text": f"第{index}个出错抽样段正文",
            })
        return items

    def _create_block(self, report: dict[str, Any]) -> dict[str, Any]:
        block_id = self._next("BLOCK")
        block = {
            "id": block_id,
            "code": "SAMPLE_QC_FAILED",
            "task_id": report.get("task_id"),
            "version_id": report.get("version_id"),
            "content_hash": report.get("content_hash"),
            "report_id": report.get("report_id"),
            "sample_id": report.get("sample_id"),
            "locations": deepcopy(report.get("failed_segments") or []),
            "status": "阻断中",
            "reason": self.build_reason(
                version_id=report.get("version_id"),
                task_id=report.get("task_id"),
                content_hash=report.get("content_hash"),
                sample_id=report.get("sample_id"),
                locations=report.get("failed_segments") or [],
                error_count=report.get("error_count"),
                segment_count=report.get("segment_count"),
            ),
        }
        self.blocks[block_id] = block
        return block

    def build_reason(
        self,
        *,
        version_id: Any = None,
        task_id: Any = None,
        content_hash: str | None = None,
        sample_id: Any = None,
        locations: list[dict[str, Any]] | None = None,
        error_count: Any = None,
        segment_count: Any = None,
        code: str = "SAMPLE_QC_FAILED",
    ) -> str:
        canonical = self.resolve_version(version_id, task_id) or _text(version_id) or "未指定版本"
        parts = [f"版本 {canonical}"]
        if _text(task_id):
            parts.append(f"任务 {_text(task_id)}")
        if content_hash:
            parts.append(f"正文指纹 {content_hash[:12]}")
        if sample_id:
            parts.append(f"质检单 {_text(sample_id)} 未通过")
        if segment_count not in (None, "") and error_count not in (None, ""):
            parts.append(f"抽样 {segment_count} 段中 {error_count} 段出错")
        location_text = []
        for loc in (locations or [])[:8]:
            seg = _first(loc.get("segment_id"), loc.get("分段编号"), "未知段")
            ms = _first(loc.get("ms_range"), loc.get("纠错范围毫秒"), "")
            excerpt = _first(loc.get("excerpt"), loc.get("original_text"), loc.get("原文本"), "")
            location_text.append(
                f"{seg}"
                + (f"[{ms}ms]" if _text(ms) else "")
                + (f"正文“{_text(excerpt)[:40]}”" if _text(excerpt) else "")
            )
        if location_text:
            parts.append("正文定位：" + "；".join(location_text))
        if code == "CONTENT_DRIFT":
            parts.append("当前取走的是新稿正文，尚无针对该指纹的复检通过记录")
            parts.append("可确认发布申请中已复检并冻结的原稿，或沿本拦截原因把新稿送重听/复检后再发")
        else:
            parts.append("请回到抽样质检完成对应正文纠错与复检；普通审核通过不会清除该阻断")
        return "发布拦截：" + "，".join(parts)

    def list_recheck_todos(
        self,
        task_id: Any = None,
        version_id: Any = None,
        status: str | None = None,
        stage: str | None = None,
        sample_id: Any = None,
        report_id: Any = None,
        include_closed: bool = False,
    ) -> list[dict[str, Any]]:
        canonical = self.resolve_version(version_id, task_id) if version_id else None
        rows = list(self.todos.values())
        if task_id:
            rows = [r for r in rows if _text(r.get("task_id")) == _text(task_id)]
        if version_id:
            rows = [
                r for r in rows
                if r.get("version_id") == canonical
                or _text(r.get("version_id")) == _text(version_id)
            ]
        if sample_id:
            rows = [r for r in rows if _text(r.get("sample_id")) == _text(sample_id)]
        if report_id:
            key = self.reports_by_external.get(_text(report_id), _text(report_id))
            rows = [r for r in rows if _text(r.get("report_id")) in {_text(report_id), key}]
        if status:
            rows = [r for r in rows if r.get("status") == status]
        elif stage == "recheck":
            rows = [r for r in rows if r.get("stage") == "待复检"]
        elif not include_closed:
            rows = [r for r in rows if r.get("status") != "已通过"]
        return sorted(rows, key=lambda r: r.get("id", ""))

    # 常见命名别名。
    get_recheck_todos = list_recheck_todos
    recheck_todo_list = list_recheck_todos
    get_recheck_todo_list = list_recheck_todos

    def link_correction(
        self,
        *,
        correction_id: Any = None,
        version_id: Any = None,
        task_id: Any = None,
        segment_id: Any = None,
        ms_range: Any = None,
        original: Any = None,
        corrected: Any = None,
        idempotency_key: Any = None,
        create_drift_todo: bool = True,
    ) -> dict[str, Any] | None:
        """把纠错单关联到待办；若属于已复检后的新改动，则创建新稿复检待办。"""
        canonical = self.resolve_version(version_id, task_id) or _text(version_id)
        order = self.remember_correction(
            correction_id=correction_id,
            idempotency_key=idempotency_key,
            version_id=canonical,
            segment_id=segment_id,
            ms_range=ms_range,
            original=original,
            corrected=corrected,
        )[1]
        target: dict[str, Any] | None = None
        for todo in self.list_recheck_todos(version_id=canonical, task_id=task_id, stage=None):
            if correction_id and todo.get("correction_id") == correction_id:
                target = todo
                break
            if segment_id and _text(todo.get("segment_id")) == _text(segment_id):
                target = todo
                break
            if ms_range and _text(todo.get("ms_range")) == _text(ms_range):
                target = todo
                break
        if target is not None and target.get("status") != "已通过":
            # 纠错确认后必须真实改变稿件指纹；全部段复检时会以最终指纹为准。
            applied = self.apply_correction(
                canonical,
                task_id=task_id,
                segment_id=segment_id or target.get("segment_id"),
                ms_range=ms_range or target.get("ms_range"),
                original=original,
                corrected=corrected,
                create_drift_todo=False,
            )
            target["correction_id"] = _text(correction_id) or target.get("correction_id")
            target["corrected_text"] = _text(corrected) or target.get("corrected_text")
            target["idempotency_key"] = _text(idempotency_key)
            target["content_hash"] = applied.get("new_hash") or target.get("content_hash")
            target["status"] = "待复检"
            target["stage"] = "待复检"
            return deepcopy(target)

        # 没有匹配到待办时，只有在首轮失败段均已关闭/复检后，才把新确认更正视为
        # “复检后又改字”的新稿漂移；首轮纠错范围对不上时不能额外制造缺段。
        has_open_qc_todos = bool(self.list_recheck_todos(
            version_id=canonical, task_id=task_id,
        ))
        # 已复检后的确认更正：应用到新稿并产生新指纹待办。
        applied = self.apply_correction(
            canonical,
            task_id=task_id,
            segment_id=segment_id,
            ms_range=ms_range,
            original=original,
            corrected=corrected,
            create_drift_todo=False,
        )
        drift = applied.get("drift_todo")
        if drift:
            drift["correction_id"] = _text(correction_id)
            drift["idempotency_key"] = _text(idempotency_key)
            self.todos[drift["id"]] = drift
            return deepcopy(drift)
        if create_drift_todo and applied.get("changed") and not has_open_qc_todos:
            return self.create_drift_todo(
                canonical,
                task_id=task_id,
                content_hash=applied.get("new_hash"),
                segment_id=segment_id,
                ms_range=ms_range,
                original=original,
                corrected=corrected,
                correction_id=correction_id,
            )
        return None

    def create_drift_todo(
        self,
        version_id: Any,
        *,
        task_id: Any = None,
        content_hash: str | None = None,
        segment_id: Any = None,
        ms_range: Any = None,
        original: Any = None,
        corrected: Any = None,
        correction_id: Any = None,
    ) -> dict[str, Any]:
        canonical = self.resolve_version(version_id, task_id) or _text(version_id)
        todo_id = self._next("RCTD-DRIFT")
        todo = {
            "id": todo_id,
            "todo_id": todo_id,
            "report_id": None,
            "sample_id": None,
            "block_id": None,
            "task_id": _text(task_id) or None,
            "version_id": canonical,
            "content_hash": content_hash,
            "segment_id": _text(segment_id) or f"{canonical}-CHANGED",
            "ms_range": _text(ms_range),
            "original_text": _text(original),
            "excerpt": _text(original) or "已复检后又发生确认更正的正文",
            "corrected_text": _text(corrected),
            "correction_id": _text(correction_id) or None,
            "status": "待复检",
            "stage": "新稿待复检",
            "recheck_hash": None,
            "reviewer": None,
            "reason": self.build_reason(
                version_id=canonical,
                task_id=task_id,
                content_hash=content_hash,
                locations=[{
                    "segment_id": segment_id,
                    "ms_range": ms_range,
                    "excerpt": original or corrected,
                }],
                code="CONTENT_DRIFT",
            ),
        }
        self.todos[todo_id] = todo
        block = {
            "id": self._next("BLOCK-DRIFT"),
            "code": "CONTENT_DRIFT",
            "task_id": todo["task_id"],
            "version_id": canonical,
            "content_hash": content_hash,
            "report_id": None,
            "sample_id": None,
            "locations": [{
                "segment_id": todo["segment_id"],
                "ms_range": todo["ms_range"],
                "excerpt": todo["excerpt"],
            }],
            "status": "阻断中",
            "reason": todo["reason"],
        }
        self.blocks[block["id"]] = block
        todo["block_id"] = block["id"]
        return deepcopy(todo)

    def complete_recheck(
        self,
        todo_id: Any = None,
        ids: list[Any] | None = None,
        report_id: Any = None,
        sample_id: Any = None,
        version_id: Any = None,
        task_id: Any = None,
        content_hash: str | None = None,
        reviewer: Any = None,
        passed: bool = True,
        results: list[dict[str, Any]] | None = None,
        require_correction: bool = False,
        **_: Any,
    ) -> tuple[bool, str, dict[str, Any]]:
        # 支持一次提交多条段复检结果。
        if results:
            for result in results:
                ok, msg, data = self.complete_recheck(
                    todo_id=result.get("todo_id") or result.get("id"),
                    reviewer=reviewer or result.get("reviewer"),
                    passed=bool(result.get("passed", True)),
                    content_hash=result.get("content_hash") or content_hash,
                    corrected=result.get("corrected_text"),
                    require_correction=require_correction,
                )
                if not ok:
                    return ok, msg, data
            return True, "全部复检段已通过", {"count": len(results)}

        targets: list[dict[str, Any]] = []
        if todo_id:
            if todo_id not in self.todos:
                return False, f"复检待办 {todo_id} 不存在", {}
            targets = [self.todos[todo_id]]
        elif ids:
            missing = [item for item in ids if item not in self.todos]
            if missing:
                return False, f"复检待办 {missing[0]} 不存在", {}
            targets = [self.todos[item] for item in ids]
        elif report_id or sample_id:
            external = _text(report_id or sample_id)
            report_key = self.reports_by_external.get(external, external)
            targets = [t for t in self.todos.values() if t.get("report_id") == report_key]
        elif version_id:
            canonical = self.resolve_version(version_id, task_id) or _text(version_id)
            actual_hash = content_hash
            if actual_hash is None:
                manuscript = self.get_manuscript(canonical, task_id=task_id)
                actual_hash = manuscript.get("content_hash") if manuscript else None
            targets = self.list_recheck_todos(version_id=canonical, task_id=task_id)
            if actual_hash:
                targets = [
                    t for t in targets
                    if not t.get("content_hash") or t.get("content_hash") == actual_hash
                ]
        if not targets:
            return False, "没有找到需要复检的待办；不能用空复检清除阻断", {}

        effective_hash = content_hash
        if not effective_hash:
            hash_version = next((t.get("version_id") for t in targets if t.get("version_id")), None)
            if hash_version:
                manuscript = self.get_manuscript(hash_version)
                if manuscript:
                    effective_hash = manuscript.get("content_hash")

        for todo in targets:
            if not passed:
                todo["status"] = "复检未通过"
                todo["stage"] = "待复检"
                return False, f"待办 {todo['id']} 复检未通过，发布继续阻断", {"todo": deepcopy(todo)}
            if require_correction and not todo.get("correction_id") and not todo.get("corrected_text"):
                return False, f"待办 {todo['id']} 尚未完成纠错，不能复检通过", {"todo": deepcopy(todo)}
            todo["status"] = "已通过"
            todo["stage"] = "已通过"
            todo["reviewer"] = _text(reviewer) or todo.get("reviewer")
            todo["recheck_hash"] = effective_hash or todo.get("content_hash")

        report_ids = {t.get("report_id") for t in targets if t.get("report_id")}
        for rid in report_ids:
            report = next((r for r in self.reports if r.get("report_id") == rid), None)
            if not report:
                continue
            remaining = [
                t for t in self.todos.values()
                if t.get("report_id") == rid and t.get("status") != "已通过"
            ]
            if not remaining:
                report["status"] = "已通过"
                hash_value = effective_hash or report.get("content_hash")
                if hash_value:
                    passed_hashes = set(report.get("passed_hashes") or [])
                    passed_hashes.add(hash_value)
                    report["passed_hashes"] = sorted(passed_hashes)
                for block in self.blocks.values():
                    if block.get("report_id") == rid and block.get("status") == "阻断中":
                        block["status"] = "已解除"
        # 漂移待办通过后，解除对应阻断。
        for todo in targets:
            if todo.get("stage") == "已通过" and todo.get("block_id"):
                block = self.blocks.get(todo["block_id"])
                if block and (not effective_hash or block.get("content_hash") == effective_hash):
                    block["status"] = "已解除"
                if effective_hash and todo.get("version_id"):
                    for report in self.reports:
                        if report.get("version_id") == todo["version_id"]:
                            hashes = set(report.get("passed_hashes") or [])
                            hashes.add(effective_hash)
                            report["passed_hashes"] = sorted(hashes)
        return True, f"{len(targets)} 个复检段已通过，对应正文阻断已解除", {"todos": deepcopy(targets)}

    # ------------------------------------------------------------------
    # 发布校验与发布申请
    # ------------------------------------------------------------------
    def _matching_blocks(
        self, canonical: str | None, task_id: str | None, actual_hash: str | None,
    ) -> list[dict[str, Any]]:
        result = []
        canonical_fold = canonical.casefold() if canonical else None
        for block in self.blocks.values():
            if block.get("status") != "阻断中":
                continue
            block_version = _text(block.get("version_id"))
            version_matches = False
            if canonical and block_version:
                resolved = self.resolve_version(block_version) or block_version
                version_matches = (
                    resolved == canonical
                    or block_version.casefold() == canonical_fold
                )
            task_only = not block_version and task_id and _text(block.get("task_id")) == _text(task_id)
            if not (version_matches or task_only):
                continue
            block_hash = _text(block.get("content_hash")) or None
            if block_hash and actual_hash and block_hash != actual_hash:
                # 旧指纹阻断若仍 active，不应误伤新指纹；新指纹会有自己的漂移阻断。
                continue
            result.append(block)
        return result

    def check_publish(
        self,
        version_id: Any = None,
        content_hash: str | None = None,
        task_id: Any = None,
        request_id: Any = None,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        if request_id:
            request = self.requests.get(_text(request_id))
            if request is None:
                return False, f"发布申请 {request_id} 不存在", None
            version_id = request.get("taken_version_id") or request.get("version_id")
            content_hash = content_hash or request.get("taken_content_hash")
            task_id = task_id or request.get("task_id")
        canonical = self.resolve_version(version_id, task_id) or _text(version_id) or None
        actual_hash = content_hash
        manuscript = None
        if canonical:
            manuscript = self.get_manuscript(canonical, content_hash=content_hash, task_id=task_id)
            if manuscript and not actual_hash:
                actual_hash = manuscript.get("content_hash")
            if manuscript and not task_id:
                task_id = manuscript.get("task_id")
        blocks = self._matching_blocks(canonical, _text(task_id) or None, actual_hash)
        if blocks:
            block = deepcopy(blocks[0])
            if canonical and not block.get("version_id"):
                report = next(
                    (r for r in self.reports if r.get("report_id") == block.get("report_id")),
                    {},
                )
                block["matched_version_id"] = canonical
                block["reason"] = self.build_reason(
                    version_id=canonical,
                    task_id=block.get("task_id") or task_id,
                    content_hash=actual_hash or block.get("content_hash"),
                    sample_id=block.get("sample_id"),
                    locations=block.get("locations") or [],
                    error_count=report.get("error_count", len(block.get("locations") or [])),
                    segment_count=report.get("segment_count"),
                    code=block.get("code", "SAMPLE_QC_FAILED"),
                )
            return False, block.get("reason") or "抽样质检阻断尚未解除", block

        if canonical:
            passed_hashes = self._passed_hashes_for_version(canonical)
            has_failed_lineage = any(
                r.get("version_id") == canonical for r in self.reports
            ) or any(b.get("version_id") == canonical for b in self.blocks.values())
            if has_failed_lineage and actual_hash and passed_hashes and actual_hash not in passed_hashes:
                reason = self.build_reason(
                    version_id=canonical,
                    task_id=task_id,
                    content_hash=actual_hash,
                    locations=[{
                        "segment_id": t.get("segment_id"),
                        "ms_range": t.get("ms_range"),
                        "excerpt": t.get("excerpt"),
                    } for t in self.list_recheck_todos(version_id=canonical, include_closed=True)[:1]],
                    code="CONTENT_DRIFT",
                )
                block = {
                    "code": "CONTENT_DRIFT",
                    "version_id": canonical,
                    "task_id": _text(task_id) or None,
                    "content_hash": actual_hash,
                    "reason": reason,
                }
                return False, reason, block
        return True, f"版本 {canonical or version_id or '未指定'} 发布校验通过", None

    def create_publish_request(
        self,
        version_id: Any = None,
        task_id: Any = None,
        content_hash: str | None = None,
        reviewed_hash: str | None = None,
        **extra: Any,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        ok, message, block = self.check_publish(version_id, content_hash, task_id)
        if not ok:
            return False, message, {"block": block}
        canonical = self.resolve_version(version_id, task_id) or _text(version_id) or self._next("PUB-VER")
        manuscript = self.get_manuscript(canonical, content_hash or reviewed_hash, task_id)
        taken_hash = content_hash or reviewed_hash
        if manuscript and not taken_hash:
            taken_hash = manuscript.get("content_hash")
        request_id = extra.get("request_id") or f"PUB-{canonical}-{len(self.requests) + 1:02d}"
        latest = self.get_manuscript(canonical, task_id=task_id)
        request = {
            "request_id": request_id,
            "id": request_id,
            "task_id": _text(task_id) or (manuscript or {}).get("task_id"),
            "version_id": canonical,
            "reviewed_version_id": canonical,
            "taken_version_id": canonical,
            "reviewed_content_hash": reviewed_hash or taken_hash,
            "taken_content_hash": taken_hash,
            "latest_content_hash": (latest or {}).get("content_hash"),
            "latest_is_different": bool(
                taken_hash and (latest or {}).get("content_hash")
                and taken_hash != (latest or {}).get("content_hash")
            ),
            "status": "待确认",
            "created": True,
            "manuscript_url": f"/api/release/manuscripts/{canonical}/content"
                + (f"?content_hash={taken_hash}" if taken_hash else ""),
            "reviewed_manuscript_url": f"/api/release/requests/{request_id}/reviewed-content",
            "latest_manuscript_url": f"/api/release/manuscripts/{canonical}/content",
        }
        request.update(extra)
        # 调用方可能显式传入 request_id=None；不能让 update 覆盖已生成的主键。
        request["request_id"] = request_id
        request["id"] = request_id
        self.requests[request_id] = request
        return True, f"发布申请 {request_id} 已创建；申请稿 {canonical} 已冻结，确认时会再次校验实际正文指纹", deepcopy(request)

    # 别名：发起发布/申请发布。
    request_publish = create_publish_request
    initiate_publish = create_publish_request

    def confirm_publish(
        self,
        request_id: Any = None,
        *,
        version_id: Any = None,
        task_id: Any = None,
        content_hash: str | None = None,
        take: str = "reviewed",
        **_: Any,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        request = self.requests.get(_text(request_id)) if request_id else None
        if request is None and request_id and self.resolve_version(request_id):
            # 兼容 confirm_publish("V1") 这种把版本号作为第一个位置参数的调用。
            version_id = version_id or request_id
            request_id = None
        if request is None and version_id:
            ok, msg, data = self.create_publish_request(version_id, task_id, content_hash)
            if not ok:
                return ok, msg, data
            request_id = data["request_id"]
            request = self.requests[request_id]
        if request is None:
            return False, "缺少发布申请编号，无法续办确认", None

        use_latest = take in {"latest", "new", "new_draft", "current"} or content_hash == request.get("latest_content_hash")
        current_manuscript = self.get_manuscript(target_version := request.get("version_id") or version_id)
        current_hash = current_manuscript.get("content_hash") if current_manuscript else None
        if current_hash:
            request["latest_content_hash"] = current_hash
        if content_hash:
            target_hash = content_hash
        elif use_latest:
            target_hash = current_hash or request.get("latest_content_hash")
        else:
            target_hash = request.get("taken_content_hash")
        target_version = request.get("taken_version_id") or request.get("version_id")
        ok, reason, block = self.check_publish(
            target_version, target_hash, request.get("task_id"),
        )
        if not ok:
            if request.get("status") != "已发布":
                request["status"] = "待确认"
            request["latest_attempt"] = "latest" if use_latest else "reviewed"
            request["last_block"] = block
            return False, reason, {"request": deepcopy(request), "block": block}
        request["status"] = "已发布"
        request["published_content_hash"] = target_hash
        request["take"] = "latest" if use_latest else "reviewed"
        publication = {
            "publication_id": self._next("PUBLISH"),
            "request_id": request["request_id"],
            "version_id": target_version,
            "task_id": request.get("task_id"),
            "content_hash": target_hash,
        }
        self.publications.append(publication)
        return True, (
            f"发布申请 {request['request_id']} 已确认；版本 {target_version} 的实际取走正文 "
            f"{_text(target_hash)[:12]} 与复检记录一致，未复检改字不会进入已发布稿件"
        ), {"request": deepcopy(request), "publication": publication}

    def publish_version(
        self, version_id: Any, task_id: Any = None, content_hash: str | None = None, **kw: Any,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        ok, msg, data = self.create_publish_request(version_id, task_id, content_hash, **kw)
        if not ok:
            return ok, msg, data
        request_id = data["request_id"]
        return self.confirm_publish(request_id, **kw)

    def get_publish_block(
        self, version_id: Any = None, content_hash: str | None = None, task_id: Any = None,
    ) -> dict[str, Any] | None:
        ok, _, block = self.check_publish(version_id, content_hash, task_id)
        return None if ok else block

    def get_publish_block_reason(
        self, version_id: Any = None, content_hash: str | None = None, task_id: Any = None,
    ) -> str | None:
        block = self.get_publish_block(version_id, content_hash, task_id)
        return None if not block else block.get("reason")

    def list_requests(self, version_id: Any = None, task_id: Any = None) -> list[dict[str, Any]]:
        rows = list(self.requests.values())
        if version_id:
            canonical = self.resolve_version(version_id, task_id) or _text(version_id)
            rows = [r for r in rows if r.get("version_id") == canonical or r.get("taken_version_id") == canonical]
        if task_id:
            rows = [r for r in rows if _text(r.get("task_id")) == _text(task_id)]
        return deepcopy(sorted(rows, key=lambda r: r.get("request_id", "")))

    # ------------------------------------------------------------------
    # 幂等纠错单
    # ------------------------------------------------------------------
    def remember_correction(
        self,
        correction_id: Any = None,
        version_id: Any = None,
        ms_range: Any = None,
        original: Any = None,
        corrected: Any = None,
        idempotency_key: Any = None,
        segment_id: Any = None,
        **fields: Any,
    ) -> tuple[bool, dict[str, Any]]:
        cid = _text(correction_id)
        explicit_key = _text(idempotency_key)
        if explicit_key and explicit_key in self.correction_orders:
            return False, deepcopy(self.correction_orders[explicit_key])
        if cid:
            for order in self.correction_orders.values():
                if order.get("correction_id") == cid:
                    return False, deepcopy(order)
        payload_key = "|".join([
            _text(version_id), _text(segment_id), _text(ms_range),
            _text(original), _text(corrected),
        ])
        key = explicit_key or (f"CIDEM-{hashlib.sha256(payload_key.encode()).hexdigest()[:16]}" if payload_key.strip("|") else self._next("CIDEM"))
        if not explicit_key:
            for existing_key, order in self.correction_orders.items():
                if not order.get("idempotency_key") and (
                    order.get("correction_id") == cid
                    or "|".join([
                        _text(order.get("version_id")), _text(order.get("segment_id")),
                        _text(order.get("ms_range")), _text(order.get("original")),
                        _text(order.get("corrected")),
                    ]) == payload_key
                ):
                    return False, deepcopy(order)
        order = {
            "idempotency_key": key,
            "correction_id": cid or key,
            "version_id": _text(version_id) or None,
            "segment_id": _text(segment_id) or None,
            "ms_range": _text(ms_range) or None,
            "original": _text(original),
            "corrected": _text(corrected),
            "status": "已登记",
        }
        order.update(fields)
        self.correction_orders[key] = order
        return True, deepcopy(order)

    def count_correction_orders(self, version_id: Any = None) -> int:
        if not version_id:
            return len(self.correction_orders)
        canonical = self.resolve_version(version_id) or _text(version_id)
        return sum(1 for o in self.correction_orders.values() if o.get("version_id") == canonical)

    def snapshot(self) -> dict[str, Any]:
        return {
            "manuscripts": deepcopy(self.manuscripts),
            "reports": deepcopy(self.reports),
            "todos": list(self.todos.values()),
            "blocks": list(self.blocks.values()),
            "correction_orders": list(self.correction_orders.values()),
            "requests": list(self.requests.values()),
            "publications": deepcopy(self.publications),
        }


def _first(*values: Any) -> Any:
    for value in values:
        if value not in (None, ""):
            return value
    return None


release_flow = ReleaseFlow()
