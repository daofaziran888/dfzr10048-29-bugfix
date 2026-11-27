"""转写版本落库与发布校验领域服务。

版本上展示的拦截原因必须能定位到具体版本、抽样质检单和正文段/文本。发布确认时
校验的是发布申请冻结并实际取走的正文指纹，而不是列表中可能已经变化的最新稿。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.release_flow import release_flow
from app.store import store


class TranscriptVersionService(BaseModuleService):
    MODULE = "transcript_version"
    ENTITY = "版本记录"
    OPERATION_TERM = "落库"
    LIST_FIELDS = ["版本编号", "关联任务", "版本号", "父版本号", "变更行数", "变更摘要", "生效时间", "被引用次数", "发布申请编号", "已审稿版本", "发布拦截原因", "版本核对信息"]
    REQUIRED_FIELDS = ["版本编号", "关联任务", "版本号"]
    STATUS_ORDER = ["草稿", "过渡中", "已生效", "已废止"]
    ACTION_RULES = {"启动过渡": "过渡中", "生效版本": "已生效", "废止版本": "已废止"}
    NEGATIVE_ACTIONS = ["废止版本"]

    REQUEST_ACTIONS = {"发起发布", "申请发布", "提交发布申请", "创建发布申请", "续办发布", "发布申请"}
    CONFIRM_ACTIONS = {"确认发布", "确认发行", "放行发布", "生效版本", "发布版本", "发布"}

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if missing or entry is None:
            return None, missing
        for key in ("正文", "content", "segments", "正文指纹", "content_hash"):
            if values.get(key) is not None:
                entry[key] = values[key]
        self._register_manuscript(entry, values)
        return entry, []

    def create_version(
        self, version_id: str, task_id: str, version_no: str,
        parent: str, change_lines: int, summary: str,
        body: str | None = None, segments: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """创建新转写版本。"""
        rows = store.rows(self.MODULE)
        for r in rows:
            if r.get("版本编号") == version_id:
                return None, f"版本编号 {version_id} 已存在"
        entry = {
            "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
            "版本编号": version_id, "关联任务": task_id,
            "版本号": version_no, "父版本号": parent,
            "变更行数": str(change_lines), "变更摘要": summary,
            "生效时间": "-", "被引用次数": "0",
            "status": "草稿", "pending": True, "abnormal": False,
        }
        if body is not None:
            entry["正文"] = body
        if segments is not None:
            entry["segments"] = segments
        rows.append(entry)
        self._register_manuscript(entry, {"body": body, "segments": segments})
        return entry, f"版本 {version_id} 已创建"

    # ------------------------------------------------------------------
    # 稿件和发布闸适配
    # ------------------------------------------------------------------
    def _register_manuscript(self, entry: dict[str, Any], context: dict[str, Any] | None = None) -> None:
        ctx = context or {}
        code = entry.get("版本编号")
        if not code:
            return
        existing = release_flow.get_manuscript(code)
        explicit_keys = ("body", "正文", "content", "segments", "content_hash", "正文指纹")
        has_explicit = any(ctx.get(key) is not None for key in explicit_keys)
        if existing is not None and not has_explicit:
            # 发布闸中的稿件可能已被确认纠错更新；通用版本行里的初始正文快照是陈旧的，
            # 不能在列表刷新/发布校验时用它覆盖新指纹。
            if existing.get("content_hash"):
                entry["正文指纹"] = existing["content_hash"]
            return
        body = ctx.get("body", ctx.get("正文", entry.get("正文")))
        content = ctx.get("content", entry.get("content"))
        segments = ctx.get("segments", entry.get("segments"))
        content_hash = ctx.get("content_hash") or ctx.get("正文指纹") or entry.get("正文指纹")
        manuscript = release_flow.register_manuscript(
            version_id=code,
            task_id=entry.get("关联任务"),
            version_label=entry.get("版本号"),
            body=body,
            content=content,
            segments=segments,
            content_hash=content_hash,
            parent_version_id=entry.get("父版本号"),
        )
        if manuscript.get("content_hash"):
            entry["正文指纹"] = manuscript["content_hash"]

    def _sync_qc(self) -> None:
        # 局部导入避免服务注册表初始化阶段的循环依赖。
        from app.services.sample_qc import SampleQcService

        SampleQcService().sync_reports()

    def _find_entry(self, version: Any) -> dict[str, Any] | None:
        if isinstance(version, dict):
            return version
        text = str(version or "").strip()
        if not text:
            return None
        if text.isdigit():
            entry = store.find(self.MODULE, int(text))
            if entry is not None:
                return entry
        rows = store.rows(self.MODULE)
        for row in rows:
            if row.get("版本编号") == text or row.get("版本号") == text:
                return row
        return None

    def check_publish(
        self,
        version: Any = None,
        content_hash: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        """校验指定版本/正文是否可发布，并把拦截原因回写到版本行。"""
        entry = self._find_entry(version) if version is not None else None
        ctx = context or {}
        if entry is None and version is not None:
            # 允许测试或调用方直接使用尚未落入通用表的版本号。
            ok, msg, block = release_flow.check_publish(version, content_hash, ctx.get("task_id"))
            return ok, msg, block
        if entry is None:
            return False, "未指定待发布版本", None
        return self.hydrate_publish_state(entry, context, content_hash=content_hash)

    def hydrate_publish_state(
        self,
        entry: dict[str, Any],
        context: dict[str, Any] | None = None,
        content_hash: str | None = None,
    ) -> tuple[bool, str, dict[str, Any] | None]:
        ctx = context or {}
        self._register_manuscript(entry, ctx)
        self._sync_qc()
        code = entry.get("版本编号")
        task_id = entry.get("关联任务")
        target_hash = content_hash or ctx.get("content_hash") or ctx.get("正文指纹") or entry.get("正文指纹")
        ok, reason, block = release_flow.check_publish(code, target_hash, task_id)

        request_id = entry.get("发布申请编号") or ctx.get("request_id")
        request = release_flow.requests.get(str(request_id)) if request_id else None
        if request is None:
            requests = release_flow.list_requests(code, task_id)
            pending = [r for r in requests if r.get("status") == "待确认"]
            if pending:
                request = pending[-1]
        if request is not None:
            entry["发布申请编号"] = request.get("request_id")
            entry["发布确认状态"] = request.get("status")
            entry["已审稿版本"] = request.get("reviewed_version_id") or code
            entry["申请取走正文指纹"] = (request.get("taken_content_hash") or "")[:12]
            latest_hash = request.get("latest_content_hash")
            current = release_flow.get_manuscript(code, task_id=task_id)
            if current:
                latest_hash = current.get("content_hash") or latest_hash
            entry["当前新稿指纹"] = (latest_hash or "")[:12]
            reviewed_hash = request.get("taken_content_hash")
            if latest_hash and reviewed_hash and latest_hash != reviewed_hash:
                reviewed_version = request.get("reviewed_version_id") or request.get("taken_version_id") or code
                entry["版本核对信息"] = (
                    f"列表当前稿已显示为新稿（当前版本 {code}，指纹 {latest_hash[:12]}）；"
                    f"发布申请 {request.get('request_id')} 冻结的已审稿版本为 {reviewed_version}，"
                    f"指纹为 {reviewed_hash[:12]}。"
                    "可核对并确认发出原已审稿，也可沿发布拦截原因把新稿送重听/复检后再发。"
                )
                entry["原稿是否可发"] = "是" if release_flow.check_publish(
                    request.get("taken_version_id"), reviewed_hash, task_id,
                )[0] else "否"
            else:
                entry["版本核对信息"] = "当前稿与发布申请使用的已复检稿一致"

        if ok:
            entry["发布拦截原因"] = ""
            entry["publish_block"] = None
        else:
            entry["发布拦截原因"] = reason
            entry["publish_block"] = block
            entry["abnormal"] = True
        return ok, reason, block

    def get_publish_block_reason(self, version: Any) -> str | None:
        ok, _, block = self.check_publish(version)
        return None if ok else (block or {}).get("reason")

    def get_publish_block(self, version: Any) -> dict[str, Any] | None:
        _, _, block = self.check_publish(version)
        return block

    def can_publish(self, version: Any, content_hash: str | None = None) -> bool:
        ok, _, _ = self.check_publish(version, content_hash)
        return ok

    validate_publish = check_publish
    get_block_reason = get_publish_block_reason

    def list_entries(self, **kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        rows, total = super().list_entries(**kwargs)
        for row in rows:
            try:
                self.hydrate_publish_state(row)
            except Exception:
                # 列表读取不能因为联动状态异常而白屏；具体动作会再次执行并返回错误。
                continue
        return rows, total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        if entry is not None:
            self.hydrate_publish_state(entry)
        return entry

    def get_content(self, version: Any, content_hash: str | None = None) -> dict[str, Any] | None:
        """打开版本正文；content_hash 可打开发布申请冻结的旧稿快照。"""
        entry = self._find_entry(version)
        if entry is not None:
            self._register_manuscript(entry)
            code = entry.get("版本编号")
            manuscript = release_flow.get_manuscript(code, content_hash, entry.get("关联任务"))
            if manuscript is not None:
                manuscript["row"] = {k: v for k, v in entry.items() if k not in {"正文", "segments"}}
                return manuscript
            return {
                "version_id": code,
                "版本编号": code,
                "body": entry.get("正文", ""),
                "segments": entry.get("segments", []),
                "content_hash": entry.get("正文指纹"),
            }
        return release_flow.get_manuscript(version, content_hash)

    def create_publish_request(
        self, version: Any, context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any] | None]:
        entry = self._find_entry(version)
        if entry is None:
            return None, f"版本 {version} 不存在", None
        ctx = context or {}
        ok, reason, _ = self.hydrate_publish_state(entry, ctx)
        if not ok:
            return None, reason, {"block": entry.get("publish_block")}
        ok, message, request = release_flow.create_publish_request(
            entry.get("版本编号"),
            entry.get("关联任务"),
            ctx.get("content_hash") or entry.get("正文指纹"),
            reviewed_hash=ctx.get("reviewed_hash"),
            request_id=ctx.get("request_id"),
        )
        if not ok:
            block = (request or {}).get("block")
            entry["发布拦截原因"] = message
            entry["publish_block"] = block
            return None, message, request
        entry["status"] = "过渡中"
        entry["pending"] = True
        entry["发布申请编号"] = request["request_id"]
        entry["发布确认状态"] = "待确认"
        entry["申请取走正文指纹"] = (request.get("taken_content_hash") or "")[:12]
        entry["已审稿版本"] = entry.get("版本编号")
        entry["发布拦截原因"] = ""
        entry["发布申请"] = request
        if request.get("latest_is_different"):
            entry["版本核对信息"] = "已存在更新稿；发布申请保留已复检稿快照"
        return entry, message, request

    def confirm_publish(
        self, version: Any = None, context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        ctx = context or {}
        entry = self._find_entry(version) if version is not None else None
        request_id = ctx.get("request_id") or ctx.get("publish_request_id")
        if entry is not None and not request_id:
            request_id = entry.get("发布申请编号")
        if request_id:
            take = ctx.get("take") or ctx.get("release_choice") or "reviewed"
            ok, message, data = release_flow.confirm_publish(
                request_id,
                take=take,
                version_id=entry.get("版本编号") if entry else version,
                task_id=entry.get("关联任务") if entry else ctx.get("task_id"),
                content_hash=ctx.get("content_hash"),
            )
        elif entry is not None:
            self.hydrate_publish_state(entry, ctx)
            ok, message, data = release_flow.publish_version(
                entry.get("版本编号"), entry.get("关联任务"), ctx.get("content_hash"),
            )
        else:
            return None, f"版本 {version} 不存在，无法发布"

        if not ok:
            block = (data or {}).get("block")
            if entry is not None:
                entry["发布拦截原因"] = message
                entry["publish_block"] = block
                entry["abnormal"] = True
            return None, message

        if entry is not None:
            request = (data or {}).get("request") or {}
            entry["status"] = "已生效"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["生效时间"] = datetime.now().strftime("%Y-%m-%d %H:%M")
            entry["发布确认状态"] = "已发布"
            entry["发布拦截原因"] = ""
            entry["publish_block"] = None
            if request.get("published_content_hash"):
                entry["实际发布指纹"] = request["published_content_hash"][:12]
        return entry, message

    # 常见语义别名。
    request_publish = create_publish_request

    def publish(self, version: Any, context: dict[str, Any] | None = None):
        return self.confirm_publish(version, context)

    publish_version = publish

    def run_action(
        self, entry_id: int, action: str, context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action in self.REQUEST_ACTIONS:
            entry, message, _ = self.create_publish_request(entry, context)
            return entry, message
        if action in self.CONFIRM_ACTIONS:
            return self.confirm_publish(entry, context)
        return super().run_action(entry_id, action, context)

    def get_effective_version(self, task_id: str) -> dict[str, Any] | None:
        """获取指定任务的当前生效版本。"""
        rows = store.rows(self.MODULE)
        for r in rows:
            if r.get("关联任务") == task_id and r.get("status") == "已生效":
                return r
        return None

    def is_referenced(self, version_id: str) -> bool:
        """检查版本是否被字幕包引用。"""
        rows = store.rows(self.MODULE)
        for r in rows:
            if r.get("版本编号") == version_id:
                return int(r.get("被引用次数", "0")) > 0
        return False

    def increment_ref_count(self, version_id: str) -> tuple[bool, str]:
        """增加版本的被引用次数。"""
        rows = store.rows(self.MODULE)
        for r in rows:
            if r.get("版本编号") == version_id:
                current = int(r.get("被引用次数", "0"))
                r["被引用次数"] = str(current + 1)
                return True, f"版本 {version_id} 引用次数: {current + 1}"
        return False, f"版本 {version_id} 不存在"

    def get_versions_by_task(self, task_id: str) -> list[dict[str, Any]]:
        """获取指定任务的全部版本记录，按版本号排序。"""
        rows = store.rows(self.MODULE)
        vers = [r for r in rows if r.get("关联任务") == task_id]
        vers.sort(key=lambda r: r.get("版本号", "v0"))
        return vers
