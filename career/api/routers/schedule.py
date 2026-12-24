"""OfferPilot 智能日程 REST 路由：真实日程、课程表、邮件与规划工作流。"""
from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from pydantic import AwareDatetime

from career.api.deps import get_schedule_workspace
from career.api.errors import ERROR_RESPONSES
from career.api.schedule_schemas import (
    AssistantHandoffRequest,
    ConflictCheckRequest,
    CourseCancelRequest,
    CourseConfirmRequest,
    CourseConfirmResponse,
    CourseDraftUpdateRequest,
    CourseManualDraftRequest,
    CourseTableRemoveRequest,
    FreeSlotsRequest,
    MailExtractRequest,
    PlanningChooseRequest,
    PlanningCreateRequest,
    PlanningDecisionRequest,
    PlanningReplyRequest,
    PlanningResumeRequest,
    PreparationPlanRequest,
    ScheduleCreateRequest,
    ScheduleRemovedResponse,
    ScheduleUpdateRequest,
)
from career.mail.events import JobMailEvent
from career.mail.models import MailSyncResult
from career.schedule.course_models import CourseDraft, CourseDraftPatch, CourseFileError, CourseTable
from career.schedule.course_parser import MAX_COURSE_FILE_BYTES
from career.schedule.models import ConflictCheckResult, ScheduleItem, TimeRange
from career.schedule.planning_workspace_service import PlanningTaskView
from career.schedule.workspace_service import (
    AssistantHandoffView,
    FreeSlotResponse,
    PreparationPlanView,
    ScheduleMutationView,
    ScheduleWorkspaceService,
    ScheduleWorkspaceView,
)

router = APIRouter(prefix="/api/schedule", tags=["智能日程"], responses=ERROR_RESPONSES)


@router.get("/workspace", response_model=ScheduleWorkspaceView, summary="查询真实日程工作区与事务中心")
def get_workspace(
    start: AwareDatetime | None = Query(default=None, description="ISO 8601 时间，必须带时区"),
    end: AwareDatetime | None = Query(default=None, description="ISO 8601 时间，必须带时区"),
    tz: str = Query(default="Asia/Shanghai", max_length=64),
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.workspace(start=start, end=end, tz=tz)


@router.post("/items", response_model=ScheduleMutationView, status_code=201, summary="新建真实日程并返回后端冲突检测结果")
def create_schedule_item(
    payload: ScheduleCreateRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.create_item(
        title=payload.title,
        kind=payload.kind,
        flexibility=payload.flexibility,
        start=payload.start,
        end=payload.end,
        location=payload.location,
        note=payload.note,
        linked_application_id=payload.linked_application_id,
    )


@router.patch("/items/{item_id}", response_model=ScheduleMutationView, summary="编辑真实日程并重新检测冲突")
def update_schedule_item(
    item_id: str,
    payload: ScheduleUpdateRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
    return service.update_item(item_id, changes=changes, expected_updated_at=payload.expected_updated_at)


@router.delete("/items/{item_id}", response_model=ScheduleRemovedResponse, summary="按版本删除非课程日程")
def delete_schedule_item(
    item_id: str,
    expected_updated_at: AwareDatetime = Query(..., description="日程当前 updated_at 版本，必须带时区"),
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return ScheduleRemovedResponse(
        removed=service.delete_item(item_id, expected_updated_at=expected_updated_at)
    )


@router.post("/conflicts/check", response_model=ConflictCheckResult, summary="检测指定窗口的日程冲突")
def check_conflicts(
    payload: ConflictCheckRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.check_conflicts(
        TimeRange(start=payload.start, end=payload.end), buffer_minutes=payload.buffer_minutes
    )


@router.post("/free-slots", response_model=FreeSlotResponse, summary="按真实全部日程计算空闲时间")
def find_free_slots(
    payload: FreeSlotsRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.find_free(
        TimeRange(start=payload.start, end=payload.end),
        min_minutes=payload.min_minutes,
        buffer_minutes=payload.buffer_minutes,
    )


@router.post("/preparation-plan", response_model=PreparationPlanView, summary="按真实空闲时间生成面试/笔试准备任务建议（不自动写入）")
def generate_preparation_plan(
    payload: PreparationPlanRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.preparation_plan(
        item_id=payload.item_id,
        window=TimeRange(start=payload.start, end=payload.end),
        session_minutes=payload.session_minutes,
        max_sessions=payload.max_sessions,
        buffer_minutes=payload.buffer_minutes,
    )


@router.get("/course-template", summary="下载标准课程表模板")
def download_course_template(
    format: Literal["xlsx", "csv"] = Query(default="xlsx"),
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    if format == "csv":
        return Response(
            content=service.course.template_csv(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="careerflow-course-template.csv"'},
        )
    return Response(
        content=service.course.template_xlsx(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="careerflow-course-template.xlsx"'},
    )


@router.post("/course-import/files", response_model=CourseDraft, status_code=201, summary="解析 Excel / CSV 为可编辑课程导入草稿")
async def import_course_file(
    file: Annotated[UploadFile, File(...)],
    replace_table_id: Annotated[str | None, Form()] = None,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    data = await file.read(MAX_COURSE_FILE_BYTES + 1)
    if len(data) > MAX_COURSE_FILE_BYTES:
        raise CourseFileError("文件超过 5 MB 上限，请精简后导入。")
    return service.course.create_from_file(file.filename or "", data, replace_table_id=replace_table_id)


@router.post("/course-import/manual", response_model=CourseDraft, status_code=201, summary="创建手动录入课程草稿")
def create_manual_course_draft(
    payload: CourseManualDraftRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.course.create_manual(
        term_name=payload.term_name,
        first_week_start=payload.first_week_start,
        timezone_name=payload.timezone,
        period_times=payload.period_times,
        entries=payload.entries,
        replace_table_id=payload.replace_table_id,
    )


@router.post("/course-import/screenshot", response_model=CourseDraft, status_code=201, summary="明确授权后识别课程表截图")
async def import_course_screenshot(
    file: Annotated[UploadFile, File(...)],
    consented: Annotated[bool, Form(...)],
    replace_table_id: Annotated[str | None, Form()] = None,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    data = await file.read(10 * 1024 * 1024 + 1)
    return service.course.create_from_screenshot(
        file.filename or "", data, consented=consented, replace_table_id=replace_table_id
    )


@router.get("/course-import/{draft_id}", response_model=CourseDraft, summary="读取课程导入草稿与校验问题")
def get_course_draft(
    draft_id: str,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.course.get_draft(draft_id)


@router.patch("/course-import/{draft_id}", response_model=CourseDraft, summary="人工修改课程导入草稿（乐观并发）")
def update_course_draft(
    draft_id: str,
    payload: CourseDraftUpdateRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    patch_fields = payload.model_dump(exclude_unset=True, exclude={"expected_revision"})
    patch = CourseDraftPatch.model_validate(patch_fields)
    return service.course.update_draft(draft_id, patch, expected_revision=payload.expected_revision)


@router.post("/course-import/{draft_id}/confirm", response_model=CourseConfirmResponse, summary="用户确认后原子写入真实课程日程")
def confirm_course_draft(
    draft_id: str,
    payload: CourseConfirmRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    table, created = service.course.confirm_draft(
        draft_id, expected_revision=payload.expected_revision, acknowledged=payload.acknowledged
    )
    return CourseConfirmResponse(table=table, created=created)


@router.post("/course-import/{draft_id}/cancel", response_model=CourseDraft, summary="取消导入草稿（不改变已生效课程表）")
def cancel_course_draft(
    draft_id: str,
    payload: CourseCancelRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.course.cancel_draft(draft_id, expected_revision=payload.expected_revision)


@router.delete("/course-tables/{table_id}", response_model=ScheduleRemovedResponse, summary="事务移除课程表及仅归属于它的课程日程")
def remove_course_table(
    table_id: str,
    payload: CourseTableRemoveRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return ScheduleRemovedResponse(
        removed=service.course.remove_table(
            table_id,
            expected_revision=payload.expected_revision,
            acknowledged=payload.acknowledged,
        )
    )


@router.post("/mail/sync", response_model=MailSyncResult, summary="只读同步招聘邮箱（不发送、不标记已读）")
def sync_mail(service: ScheduleWorkspaceService = Depends(get_schedule_workspace)):
    return service.mail.sync()


@router.post("/mail/extract", response_model=list[JobMailEvent], summary="显式授权后将邮件正文交模型识别为招聘事件")
def extract_mail_events(
    payload: MailExtractRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.mail.extract_events(
        payload.message_id,
        consented=payload.consented,
        account_id=payload.account_id,
        mailbox=payload.mailbox,
        source_version=payload.source_version,
    )


@router.get("/planning/tasks", response_model=list[PlanningTaskView], summary="查询真实规划任务与 LangGraph 进度")
def list_planning_tasks(service: ScheduleWorkspaceService = Depends(get_schedule_workspace)):
    return service.planning.list_tasks()


@router.post("/planning/tasks/from-event", response_model=PlanningTaskView, status_code=201, summary="从招聘事件创建并启动真实规划工作流")
def create_planning_task(
    payload: PlanningCreateRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.planning.create_from_event(
        event_id=payload.event_id,
        title=payload.title,
        start=payload.start,
        end=payload.end,
        candidate_windows=payload.candidate_windows,
        buffer_minutes=payload.buffer_minutes,
        confirmed=payload.confirmed,
    )


@router.get("/planning/tasks/{task_id}", response_model=PlanningTaskView, summary="读取单个规划任务当前等待点或终态")
def get_planning_task(
    task_id: str,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.planning.get_task(task_id)


@router.post("/planning/tasks/{task_id}/start", response_model=PlanningTaskView, summary="用户明确启动尚未开始的规划任务")
def start_planning_task(
    task_id: str,
    payload: PlanningResumeRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.planning.start_task(task_id, confirmed=payload.confirmed)


@router.post("/planning/tasks/{task_id}/choose-candidate", response_model=PlanningTaskView, summary="用户选择当前版本的候选时段")
def choose_planning_candidate(
    task_id: str,
    payload: PlanningChooseRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.planning.choose_candidate(
        task_id, plan_version=payload.plan_version, candidate_id=payload.candidate_id, confirmed=payload.confirmed
    )


@router.post("/planning/tasks/{task_id}/communication", response_model=PlanningTaskView, summary="确认或拒绝模拟改期沟通（绝不发送真实邮件）")
def decide_planning_communication(
    task_id: str,
    payload: PlanningDecisionRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.planning.decide_communication(
        task_id, plan_version=payload.plan_version, decision=payload.decision, acknowledged=payload.acknowledged
    )


@router.post("/planning/tasks/{task_id}/registration", response_model=PlanningTaskView, summary="用户确认后由工作流校验并登记真实日程")
def decide_planning_registration(
    task_id: str,
    payload: PlanningDecisionRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.planning.decide_registration(
        task_id, plan_version=payload.plan_version, decision=payload.decision, acknowledged=payload.acknowledged
    )


@router.post("/planning/tasks/{task_id}/reply", response_model=PlanningTaskView, summary="记录用户明确输入的招聘方模拟回复，不接收真实邮件")
def submit_planning_reply(
    task_id: str,
    payload: PlanningReplyRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.planning.submit_reply(
        task_id,
        plan_version=payload.plan_version,
        communication_id=payload.communication_id,
        reply_type=payload.reply_type,
        proposed_time=payload.proposed_time,
        confirmed=payload.confirmed,
    )


@router.post("/planning/tasks/{task_id}/resume", response_model=PlanningTaskView, summary="受控恢复已有有效批准的执行中断")
def resume_planning_task(
    task_id: str,
    payload: PlanningResumeRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.planning.resume_task(task_id, confirmed=payload.confirmed)


@router.post("/assistant-handoff", response_model=AssistantHandoffView, summary="生成服务端日程上下文提示，用户仍需在助手页主动发送")
def assistant_handoff(
    payload: AssistantHandoffRequest,
    service: ScheduleWorkspaceService = Depends(get_schedule_workspace),
):
    return service.assistant_handoff(
        item_id=payload.item_id, task_id=payload.task_id, request=payload.request
    )


__all__ = ["router"]