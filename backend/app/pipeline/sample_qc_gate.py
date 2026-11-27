"""抽样质检闸：字错率阈值校验与阻断放行。

核心行为：
- 抽样统计字错率
- 字错率超限时阻断版本生效
- 阻断后触发纠错回路
- 放行后才允许版本过渡至生效
"""
from __future__ import annotations

from typing import Any

from app.pipeline.release_flow import ReleaseFlow


class SampleQcRecord:
    """质检样本记录。"""

    def __init__(
        self, sample_id: str, task_id: str, segment_count: int,
        error_count: int, error_rate: float, threshold: float,
    ):
        self.sample_id = sample_id
        self.task_id = task_id
        self.segment_count = segment_count
        self.error_count = error_count
        self.error_rate = error_rate
        self.threshold = threshold
        self.blocked = self.error_rate > self.threshold
        self.correction_triggered = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_id": self.sample_id,
            "task_id": self.task_id,
            "segment_count": self.segment_count,
            "error_count": self.error_count,
            "error_rate": self.error_rate,
            "threshold": self.threshold,
            "blocked": self.blocked,
            "correction_triggered": self.correction_triggered,
        }


class SampleQcGate:
    """抽样质检闸门。"""

    def __init__(self, default_threshold: float = 0.05) -> None:
        self.default_threshold = default_threshold
        self._records: list[SampleQcRecord] = []
        self._blocked_tasks: set[str] = set()
        # 每个 gate 持有独立的版本/正文级状态，避免不同测试或任务互相串扰。
        self.flow = ReleaseFlow()

    def evaluate(
        self, task_id: str, segment_count: int,
        error_count: int, threshold: float | None = None,
    ) -> SampleQcRecord:
        """评估字错率并决定是否阻断。"""
        thresh = threshold if threshold is not None else self.default_threshold
        error_rate = error_count / max(segment_count, 1)
        record = SampleQcRecord(
            sample_id=f"QC-{task_id}-{len(self._records) + 1:04d}",
            task_id=task_id,
            segment_count=segment_count,
            error_count=error_count,
            error_rate=error_rate,
            threshold=thresh,
        )
        self._records.append(record)
        if record.blocked:
            self._blocked_tasks.add(task_id)
            # 已触发纠错流程，但不能把“已触发”误当成“已复检通过”并清除阻断。
            record.correction_triggered = True
            self.flow.submit_qc_report(
                task_id=task_id,
                sample_id=record.sample_id,
                external_id=record.sample_id,
                segment_count=segment_count,
                error_count=error_count,
                threshold=thresh,
            )
        return record

    def is_blocked(self, task_id: str) -> bool:
        """检查任务是否被阻断。"""
        return task_id in self._blocked_tasks

    def get_blocked_tasks(self) -> set[str]:
        """获取所有被阻断的任务 ID。"""
        return set(self._blocked_tasks)

    def clear_block(self, task_id: str) -> tuple[bool, str]:
        """显式清除任务级阻断。

        新代码不应在质检/审核结果回调里自动调用它；保留方法是为了兼容旧调用和
        明确的人工解封。版本/正文级阻断请使用 complete_recheck。
        """
        changed = False
        if task_id in self._blocked_tasks:
            self._blocked_tasks.discard(task_id)
            changed = True
            for rec in self._records:
                if rec.task_id == task_id:
                    rec.correction_triggered = True
        for block in self.flow.blocks.values():
            if block.get("task_id") == task_id and block.get("status") == "阻断中":
                block["status"] = "已解除"
                changed = True
        if changed:
            return True, f"任务 {task_id} 阻断已清除"
        return False, f"任务 {task_id} 未被阻断"

    # ------------------------------------------------------------------
    # 版本/正文级场景 API：失败样本、复检待办、幂等纠错和发布确认
    # ------------------------------------------------------------------
    def submit_report(self, **kwargs: Any) -> dict[str, Any]:
        """提交可带版本、错误段和正文指纹的抽样质检报告。"""
        if kwargs.get("threshold") is None:
            kwargs["threshold"] = self.default_threshold
        report = self.flow.submit_qc_report(**kwargs)
        task_id = report.get("task_id")
        if task_id and report.get("status") != "已通过":
            self._blocked_tasks.add(task_id)
        return report

    submit_qc_report = submit_report

    def list_recheck_todos(self, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return self.flow.list_recheck_todos(*args, **kwargs)

    get_recheck_todo_list = list_recheck_todos
    recheck_todos = list_recheck_todos

    def register_correction(
        self,
        correction_id: Any = None,
        version_id: Any = None,
        ms_range: Any = None,
        original: Any = None,
        corrected: Any = None,
        source: Any = None,
        trigger_recompute: bool = True,
        idempotency_key: Any = None,
        segment_id: Any = None,
        **kwargs: Any,
    ):
        return self.flow.remember_correction(
            correction_id=correction_id,
            idempotency_key=idempotency_key,
            version_id=version_id,
            segment_id=segment_id,
            ms_range=ms_range,
            original=original,
            corrected=corrected,
            source=source,
            trigger_recompute=trigger_recompute,
            **kwargs,
        )

    def link_correction(self, *args: Any, **kwargs: Any):
        return self.flow.link_correction(*args, **kwargs)

    def complete_recheck(self, *args: Any, **kwargs: Any):
        result = self.flow.complete_recheck(*args, **kwargs)
        # 同步旧的任务级集合：复检成功后，只要该任务在新闸中已无阻断块，就移除。
        if result[0]:
            data = result[2] or {}
            task_ids = {kwargs.get("task_id")}
            for todo in data.get("todos", []) if isinstance(data, dict) else []:
                task_ids.add(todo.get("task_id"))
            for task_id in filter(None, task_ids):
                if not any(
                    b.get("task_id") == task_id and b.get("status") == "阻断中"
                    for b in self.flow.blocks.values()
                ):
                    self._blocked_tasks.discard(task_id)
        return result

    def check_publish(self, *args: Any, **kwargs: Any):
        return self.flow.check_publish(*args, **kwargs)

    def can_publish(self, *args: Any, **kwargs: Any) -> bool:
        return self.flow.check_publish(*args, **kwargs)[0]

    def get_publish_block_reason(self, *args: Any, **kwargs: Any) -> str | None:
        return self.flow.get_publish_block_reason(*args, **kwargs)

    def request_publish(self, *args: Any, **kwargs: Any):
        return self.flow.create_publish_request(*args, **kwargs)

    create_publish_request = request_publish

    def confirm_publish(self, *args: Any, **kwargs: Any):
        return self.flow.confirm_publish(*args, **kwargs)

    def publish_version(self, *args: Any, **kwargs: Any):
        return self.flow.publish_version(*args, **kwargs)

    def snapshot(self) -> dict[str, Any]:
        return {
            "records": [r.to_dict() for r in self._records],
            "blocked_count": len(self._blocked_tasks),
            "blocked_tasks": sorted(self._blocked_tasks),
        }