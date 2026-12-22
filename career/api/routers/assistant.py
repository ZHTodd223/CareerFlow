"""AI 助手真实会话、SSE 事件、实时授权与可信上下文接口。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from career.api.assistant_schemas import (
    ApprovalCreateRequest,
    AssistantAuthorizationRequest,
    AssistantContinueRequest,
    AssistantMessageRequest,
    AssistantRetryRequest,
    AssistantSessionCreateRequest,
    AssistantSessionRenameRequest,
    TrustedJobsRequest,
    TrustedResumeRequest,
)
from career.api.deps import get_assistant_service
from career.api.errors import ERROR_RESPONSES
from career.api.trusted_inputs import require_trusted_host

router = APIRouter(
    prefix="/api/assistant",
    tags=["AI 助手"],
    responses=ERROR_RESPONSES,
)

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
    "Connection": "keep-alive",
}


def _sse_response(service, session_id: str, request_id: str) -> StreamingResponse:
    return StreamingResponse(
        service.stream_request(session_id, request_id),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/sessions", status_code=201, summary="新建助手会话")
def create_session(
    payload: AssistantSessionCreateRequest,
    service=Depends(get_assistant_service),
):
    return service.create_session(title=payload.title)


@router.get("/sessions", summary="查询助手会话列表（含历史消息与当前授权）")
def list_sessions(service=Depends(get_assistant_service)):
    return service.list_sessions()


@router.get("/sessions/{session_id}", summary="查询单个助手会话")
def get_session(session_id: str, service=Depends(get_assistant_service)):
    return service.get_session(session_id)


@router.patch("/sessions/{session_id}", summary="重命名助手会话")
def rename_session(
    session_id: str,
    payload: AssistantSessionRenameRequest,
    service=Depends(get_assistant_service),
):
    return service.rename_session(session_id, payload.title)


@router.delete("/sessions/{session_id}", summary="删除助手会话及其历史/授权/请求事件")
async def delete_session(session_id: str, service=Depends(get_assistant_service)):
    await service.delete_session(session_id)
    return {"deleted": True, "session_id": session_id}


@router.put("/sessions/{session_id}/authorizations/{scope}", summary="允许、拒绝或撤销当前会话的一项数据授权")
def update_authorization(
    session_id: str,
    scope: str,
    payload: AssistantAuthorizationRequest,
    service=Depends(get_assistant_service),
):
    return service.update_authorization(session_id, scope, payload.decision)


@router.put(
    "/sessions/{session_id}/trusted-resume",
    summary="宿主注入当前会话的已确认简历快照（需宿主令牌；服务端不重新验证来源真实性）",
    dependencies=[Depends(require_trusted_host)],
)
def set_trusted_resume(
    session_id: str,
    payload: TrustedResumeRequest,
    service=Depends(get_assistant_service),
):
    return service.set_trusted_resume(session_id, payload.resume)


@router.post(
    "/sessions/{session_id}/trusted-jobs",
    summary="宿主同步当前会话岗位快照（需宿主令牌；服务端不重新验证来源真实性）",
    dependencies=[Depends(require_trusted_host)],
)
def set_trusted_jobs(
    session_id: str,
    payload: TrustedJobsRequest,
    service=Depends(get_assistant_service),
):
    return service.set_trusted_jobs(session_id, payload.jobs)


@router.post("/sessions/{session_id}/messages", summary="发送消息并返回真实 Agent SSE 事件流")
async def send_message(
    session_id: str,
    payload: AssistantMessageRequest,
    service=Depends(get_assistant_service),
):
    await service.prepare_message(session_id, payload.prompt, payload.request_id)
    return _sse_response(service, session_id, payload.request_id)


@router.post("/sessions/{session_id}/messages/{message_id}/retry", summary="重试失败/取消的助手消息（新 request_id）")
async def retry_message(
    session_id: str,
    message_id: str,
    payload: AssistantRetryRequest,
    service=Depends(get_assistant_service),
):
    await service.prepare_retry(session_id, message_id, payload.prompt, payload.request_id)
    return _sse_response(service, session_id, payload.request_id)


@router.post("/sessions/{session_id}/authorizations/{scope}/continue", summary="授权允许后安全续跑原任务")
async def continue_after_authorization(
    session_id: str,
    scope: str,
    payload: AssistantContinueRequest,
    service=Depends(get_assistant_service),
):
    await service.prepare_continuation(session_id, scope, payload.request_id)
    return _sse_response(service, session_id, payload.request_id)


@router.post("/sessions/{session_id}/requests/{request_id}/cancel", summary="请求停止生成（协作式）")
async def cancel_request(
    session_id: str,
    request_id: str,
    service=Depends(get_assistant_service),
):
    return await service.cancel_request(session_id, request_id)


@router.get("/sessions/{session_id}/requests/{request_id}/events", summary="重放/订阅已落库的真实 SSE 事件")
async def replay_events(
    session_id: str,
    request_id: str,
    service=Depends(get_assistant_service),
):
    # 先确认会话/请求归属，避免不存在时在流建立后才发现。
    service._require_session(session_id)
    request = service.store.get_request(request_id)
    if request is None or request["session_id"] != session_id:
        from career.assistant.errors import AssistantRequestNotFoundError

        raise AssistantRequestNotFoundError(f"助手请求不存在：{request_id}")
    return _sse_response(service, session_id, request_id)


@router.post("/sessions/{session_id}/approvals", summary="显式发起本地模拟投递审批任务（Agent 无创建权限）")
def create_approval(
    session_id: str,
    payload: ApprovalCreateRequest,
    service=Depends(get_assistant_service),
):
    return service.create_approval(session_id, payload.application_id, payload.material_id)


__all__ = ["router"]