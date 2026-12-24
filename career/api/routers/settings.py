"""系统设置 API：受保护的本地配置中心。

访问保护：只接受来自本机回环地址的请求；Host/Origin 必须是回环主机；
拒绝带 Forwarded / X-Forwarded-* / Via / X-Real-IP 的反向代理流量；
所有设置请求必须携带自定义请求头 X-CareerFlow-Settings: 1（跨站页面无法静默发送）。
"""
from __future__ import annotations

import ipaddress

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from urllib.parse import urlsplit

from career.settings.schemas import (
    AiCandidate,
    AiSave,
    DatabaseCandidate,
    DatabaseSave,
    EmbeddingCandidate,
    EmbeddingSave,
    JobRadarCandidate,
    JobRadarSave,
    JobRadarUpdate,
    KnowledgeIndexRequest,
    MailCandidate,
    MailSave,
    MemorySave,
    OfferDaoCandidate,
    OfferDaoSave,
)
from career.settings.service import SettingsService

SETTINGS_HEADER = "X-CareerFlow-Settings"


def _is_loopback(value: str | None) -> bool:
    if not value:
        return False
    host = value.strip().lower()
    if host == "localhost":
        return True
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _deny() -> None:
    raise HTTPException(
        status_code=403,
        detail={"code": "settings_local_only", "message": "设置接口仅允许在受保护的本地部署中访问。"},
    )


def require_settings_access(
    request: Request,
    response: Response,
    x_settings: str | None = Header(default=None, alias=SETTINGS_HEADER),
) -> None:
    """本地访问边界：回环客户端 + 回环 Host/Origin + 自定义头（防跨站请求）。"""
    client_host = getattr(getattr(request, "client", None), "host", None)
    if not _is_loopback(client_host):
        _deny()
    host_header = request.headers.get("host", "")
    try:
        parsed_host = urlsplit("//" + host_header).hostname
    except ValueError:
        parsed_host = None
    if not _is_loopback(parsed_host):
        _deny()
    origin = request.headers.get("origin")
    if origin is not None:
        try:
            parsed_origin = urlsplit(origin)
            origin_ok = parsed_origin.scheme in ("http", "https") and _is_loopback(parsed_origin.hostname)
        except ValueError:
            origin_ok = False
        if not origin_ok:
            _deny()
    if request.headers.get("sec-fetch-site", "").lower() == "cross-site":
        _deny()
    header_names = {name.lower() for name in request.headers.keys()}
    forwarded_markers = {"forwarded", "via", "x-real-ip"}
    if any(name.startswith("x-forwarded-") for name in header_names) or forwarded_markers.intersection(header_names):
        # 反向代理转发头意味着请求可能来自本机之外；本地设置接口拒绝此类代理流量。
        _deny()
    if (x_settings or "").strip() != "1":
        raise HTTPException(
            status_code=403,
            detail={"code": "settings_header_required", "message": "缺少设置接口要求的本地请求头。"},
        )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    response.headers["Referrer-Policy"] = "no-referrer"


def _service(request: Request) -> SettingsService:
    service = getattr(request.app.state, "settings_service", None)
    if not isinstance(service, SettingsService):
        raise HTTPException(
            status_code=503,
            detail={"code": "settings_unavailable", "message": "设置服务尚未就绪。"},
        )
    return service


router = APIRouter(
    prefix="/api/settings",
    tags=["系统设置"],
    dependencies=[Depends(require_settings_access)],
)


@router.get("", summary="读取设置总览（不含任何密钥明文）")
def get_settings(request: Request) -> dict:
    return _service(request).overview()


@router.post("/knowledge/index", summary="同步知识库索引")
def index_knowledge(payload: KnowledgeIndexRequest, request: Request) -> dict:
    return _service(request).index_knowledge(payload)


@router.put("/ai", summary="保存 AI 模型配置（热更新）")
def save_ai(payload: AiSave, request: Request) -> dict:
    return _service(request).save_ai(payload)


@router.post("/ai/test", summary="用候选配置测试模型连接（不保存）")
def test_ai(payload: AiCandidate, request: Request) -> dict:
    return _service(request).test_ai(payload)


@router.post("/ai/models", summary="按候选配置获取模型列表（不保存）")
def list_ai_models(payload: AiCandidate, request: Request) -> dict:
    return _service(request).list_ai_models(payload)


@router.put("/mail", summary="保存招聘邮箱配置（热更新）")
def save_mail(payload: MailSave, request: Request) -> dict:
    return _service(request).save_mail(payload)


@router.post("/mail/test", summary="候选邮箱的只读 IMAP 登录与文件夹检测")
def test_mail(payload: MailCandidate, request: Request) -> dict:
    return _service(request).test_mail(payload)


@router.put("/offerdao", summary="保存 OfferDao API Key（热更新）")
def save_offerdao(payload: OfferDaoSave, request: Request) -> dict:
    return _service(request).save_offerdao(payload)


@router.post("/offerdao/test", summary="OfferDao 最小在线连接检测")
def test_offerdao(payload: OfferDaoCandidate, request: Request) -> dict:
    return _service(request).test_offerdao(payload)


@router.post("/jobradar/update", summary="立即更新 Job Radar 快照")
def update_jobradar(payload: JobRadarUpdate, request: Request) -> dict:
    return _service(request).update_jobradar(payload.expected_revision)


@router.put("/jobradar", summary="保存 Job Radar 目录和更新计划")
def save_jobradar(payload: JobRadarSave, request: Request) -> dict:
    return _service(request).save_jobradar(payload)


@router.post("/jobradar/test", summary="检测 Job Radar 本地目录与快照状态")
def test_jobradar(payload: JobRadarCandidate, request: Request) -> dict:
    return _service(request).test_jobradar(payload)


@router.put("/embedding", summary="保存 Embedding 配置（热更新，向量索引隔离）")
def save_embedding(payload: EmbeddingSave, request: Request) -> dict:
    return _service(request).save_embedding(payload)


@router.post("/embedding/test", summary="用固定无敏感信息文本检测 Embedding")
def test_embedding(payload: EmbeddingCandidate, request: Request) -> dict:
    return _service(request).test_embedding(payload)


@router.put("/memory", summary="保存长期记忆开关（真实影响读写行为）")
def save_memory(payload: MemorySave, request: Request) -> dict:
    return _service(request).save_memory(payload)


@router.put("/database", summary="保存 MySQL 配置（校验连接与表结构，需重启）")
def save_database(payload: DatabaseSave, request: Request) -> dict:
    return _service(request).save_database(payload)


@router.post("/database/test", summary="候选 MySQL 连接检测（只读 SELECT 1）")
def test_database(payload: DatabaseCandidate, request: Request) -> dict:
    return _service(request).test_database(payload)


@router.post("/database/schema", summary="候选 MySQL 必要表结构检查（只读 SHOW TABLES）")
def check_database_schema(payload: DatabaseCandidate, request: Request) -> dict:
    return _service(request).check_database_schema(payload)


__all__ = ["router", "SETTINGS_HEADER", "require_settings_access"]