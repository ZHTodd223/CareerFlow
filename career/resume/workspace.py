"""简历工作区应用服务：复用解析/校验/确认规则，并编排 SQLite 草稿与快照。"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from career.resume.service import (
    ResumeConflictError,
    ResumeConsentRequiredError,
    ResumeNotFoundError,
    ResumeService,
    ResumeWorkflowError,
)
from career.resume.store import ResumeStore, StoredResumeVersion, StoredResumeWorkspace
from career.schemas import JobPreferences, ResumeProfile

log = logging.getLogger("careerflow")


class ResumeWorkspaceService:
    """单用户简历工作区门面；HTML/HTTP 层只调用本服务，不直接操作存储。"""

    def __init__(
        self,
        store: ResumeStore,
        *,
        resume_service: ResumeService | None = None,
    ) -> None:
        self.store = store
        self.resume_service = resume_service if resume_service is not None else ResumeService()
        self._confirmed_listeners: list[Callable[[], None]] = []
        # 单进程 FastAPI 的工作区实例串行化提取；模型响应后再次校验修订号，
        # 同一修订的并发请求只允许一个真正调用外部模型，其余请求得到冲突错误。
        self._extract_lock = threading.Lock()

    def add_confirmed_listener(self, callback: Callable[[], None]) -> None:
        """在确认快照提交后通知受控后端服务（例如同步助手可信上下文）。"""
        self._confirmed_listeners.append(callback)

    def _notify_confirmed(self) -> None:
        for callback in list(self._confirmed_listeners):
            try:
                callback()
            except Exception as exc:  # 网络/助手存储异常不能让已提交的旧/新快照失真
                log.warning("trusted resume sync after confirmation failed: %s", type(exc).__name__)

    def get_workspace(self) -> StoredResumeWorkspace | None:
        return self.store.get_workspace()

    def upload(self, filename: str, data: bytes) -> StoredResumeWorkspace:
        """只解析并保存草稿；不调用模型，不更改当前生效版本。"""
        record = self.resume_service.load_file(filename, data)
        if record.page_count < 1 or not record.page_texts:
            raise ResumeWorkflowError("未能取得 PDF 的真实页信息，请重新上传 PDF 文件。")
        return self.store.replace_workspace(record, bytes(data))

    def extract_draft(self, expected_revision: int, *, consented: bool) -> StoredResumeWorkspace:
        if consented is not True:
            raise ResumeConsentRequiredError(
                "上传文件不代表同意外发。请先明确勾选同意，才能将简历文本发送给外部模型提取。"
            )
        with self._extract_lock:
            workspace = self.store.get_workspace()
            if workspace is None:
                raise ResumeNotFoundError("当前没有可提取的简历草稿，请先上传 PDF。")
            if workspace.record.revision != expected_revision:
                raise ResumeConflictError("简历草稿已更新，请刷新后重新确认授权。")
            if workspace.record.extracted:
                raise ResumeConflictError("当前草稿已完成信息提取；如需重新提取，请上传新的 PDF。")
            updated = self.resume_service.extract(workspace.record)
            return self.store.save_draft(updated, expected_revision=expected_revision)

    def update_draft(
        self,
        expected_revision: int,
        profile: ResumeProfile,
        preferences: JobPreferences,
    ) -> StoredResumeWorkspace:
        workspace = self.store.get_workspace()
        if workspace is None:
            raise ResumeNotFoundError("当前没有可编辑的简历草稿，请先上传 PDF。")
        if workspace.record.revision != expected_revision:
            raise ResumeConflictError("简历草稿已更新，请刷新后再编辑。")
        updated = self.resume_service.update_draft(workspace.record, profile, preferences)
        if updated.revision == workspace.record.revision:
            return workspace
        return self.store.save_draft(updated, expected_revision=expected_revision)

    def confirm(self, expected_revision: int, *, acknowledged: bool) -> StoredResumeWorkspace:
        if acknowledged is not True:
            raise ResumeWorkflowError("请先由你主动核对并勾选确认，再生成确认快照。")

        def confirm_current(record):
            return self.resume_service.confirm(record, acknowledged=True)

        workspace, _created = self.store.confirm(
            expected_revision, confirm_fn=confirm_current
        )
        # 不论新建版本还是幂等重复确认，都同步一次；内部读取唯一生效记录。
        self._notify_confirmed()
        return workspace

    def get_source_pdf(self, *, expected_revision: int | None = None) -> tuple[str, bytes]:
        source = self.store.get_source_pdf(expected_revision=expected_revision)
        if source is None:
            raise ResumeNotFoundError("当前草稿没有可用的 PDF 原件。")
        return source

    def get_page(self, page: int, *, expected_revision: int | None = None) -> tuple[str, int]:
        workspace = self.store.get_workspace()
        if workspace is None:
            raise ResumeNotFoundError("当前没有简历原文。")
        if expected_revision is not None and workspace.record.revision != expected_revision:
            raise ResumeConflictError("简历草稿已更新，请刷新后再查看原文。")
        total = workspace.page_count
        if page < 1 or page > total:
            raise ResumeNotFoundError(f"页码超出范围：{page}（共 {total} 页）。")
        page_texts = workspace.record.page_texts
        text = page_texts[page - 1] if page - 1 < len(page_texts) else ""
        return text, total

    def list_versions(self) -> list[StoredResumeVersion]:
        return self.store.list_versions()

    def get_version(self, version_id: str) -> StoredResumeVersion:
        version = self.store.get_version(version_id)
        if version is None:
            raise ResumeNotFoundError(f"简历确认版本不存在：{version_id}")
        return version

    def get_active_version(self) -> StoredResumeVersion | None:
        return self.store.get_active_version()

    def get_active_confirmed(self):
        return self.store.get_active_confirmed()


__all__ = ["ResumeWorkspaceService"]
