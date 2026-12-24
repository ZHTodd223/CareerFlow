"""设置中心的候选连接检测：全部使用最小、只读、明确目标的请求。

所有失败消息只包含受控的中文说明与异常类名/HTTP 状态码，不返回连接字符串、
密钥、上游响应正文、内部路径或堆栈。重定向一律不跟随。
"""
from __future__ import annotations

from typing import Any

import httpx

from career.settings.schema_contract import (
    SchemaContractError,
    load_schema_contract,
    required_mysql_tables,
    validate_mysql_schema,
)

CHAT_TIMEOUT_SECONDS = 15.0
EMBEDDING_TIMEOUT_SECONDS = 15.0
MODELS_TIMEOUT_SECONDS = 10.0
IMAP_TIMEOUT_SECONDS = 15.0
OFFERDAO_TIMEOUT_SECONDS = 10.0
MYSQL_TIMEOUT_SECONDS = 5
EMBEDDING_TEST_TEXT = "OfferPilot embedding connectivity check."


def _status_of(exc: BaseException) -> int | None:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def _chat_error_message(exc: BaseException) -> str:
    status = _status_of(exc)
    name = type(exc).__name__
    if isinstance(exc, httpx.TimeoutException) or "Timeout" in name:
        return "连接超时，请检查服务地址、网络或代理设置。"
    if isinstance(exc, httpx.RequestError) or "Connection" in name or "Connect" in name:
        return "无法连接模型服务，请检查服务地址与网络。"
    if status == 401 or "Authentication" in name:
        return "API Key 认证失败（HTTP 401），请检查密钥是否有效。"
    if status == 403:
        return "API Key 无权限（HTTP 403），请检查密钥权限。"
    if status == 404:
        return "服务地址或模型不存在（HTTP 404），请检查 Base URL 与模型名称。"
    if status == 429:
        return "请求被限流或额度不足（HTTP 429），请稍后再试。"
    if status is not None and status >= 500:
        return f"模型服务暂时异常（HTTP {status}）。"
    if status == 400:
        return "模型服务拒绝了本次检测请求（HTTP 400），请检查模型名称与接口兼容性。"
    if status == 301 or status == 302 or status == 307 or status == 308:
        return "服务地址返回重定向，已拒绝跟随；请直接填写最终 Base URL。"
    return f"连接测试失败（{name}）。"


def _completion_text(response: object) -> str:
    content = getattr(response, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
        return "".join(parts)
    return ""


def probe_chat(base_url: str, api_key: str, model_name: str, temperature: float) -> dict[str, Any]:
    """发送一次最小文本补全请求；不保存、不记录响应正文。"""
    from langchain_core.messages import HumanMessage

    from model.factory import build_chat_model, build_http_client

    client = build_http_client(CHAT_TIMEOUT_SECONDS)
    try:
        model = build_chat_model(
            api_key=api_key,
            base_url=base_url,
            model_name=model_name,
            temperature=temperature,
            timeout=CHAT_TIMEOUT_SECONDS,
            max_retries=0,
            http_client=client,
        )
        response = model.bind(max_tokens=16).invoke(
            [HumanMessage(content="OfferPilot connection test. Reply with OK.")]
        )
    except Exception as exc:  # 不把 str(exc) 返回前端或写日志。
        return {
            "ok": False,
            "message": _chat_error_message(exc),
            "details": {"model": model_name, "text_generation_verified": False},
        }
    finally:
        client.close()
    text = _completion_text(response).strip()
    if text:
        return {
            "ok": True,
            "message": "连接成功：模型返回了文本响应。仅文本生成已通过本次检测。",
            "details": {"model": model_name, "text_generation_verified": True},
        }
    return {
        "ok": True,
        "message": "连接成功，但未返回可见文本；文本生成能力未验证。",
        "details": {"model": model_name, "text_generation_verified": False},
    }


def probe_embedding(base_url: str, api_key: str, model_name: str) -> dict[str, Any]:
    """用固定无敏感信息文本调用一次 Embedding；不使用真实简历、邮件或记忆。"""
    from model.factory import build_embedding_model, build_http_client

    client = build_http_client(EMBEDDING_TIMEOUT_SECONDS)
    try:
        embedding = build_embedding_model(
            api_key=api_key,
            base_url=base_url,
            model_name=model_name,
            check_embedding_ctx_length=False,
            timeout=EMBEDDING_TIMEOUT_SECONDS,
            max_retries=0,
            http_client=client,
        )
        vector = embedding.embed_query(EMBEDDING_TEST_TEXT)
    except Exception as exc:
        return {
            "ok": False,
            "message": _chat_error_message(exc),
            "details": {"model": model_name, "test_text": "fixed-public-text"},
        }
    finally:
        client.close()
    if (
        not isinstance(vector, list)
        or not vector
        or any(isinstance(value, bool) or not isinstance(value, (int, float)) for value in vector)
    ):
        return {
            "ok": False,
            "message": "Embedding 服务返回了无法识别的向量格式，未确认连接成功。",
            "details": {"model": model_name},
        }
    return {
        "ok": True,
        "message": f"Embedding 连接成功：固定测试文本返回 {len(vector)} 维向量。",
        "details": {"model": model_name, "dimension": len(vector), "test_text": "fixed-public-text"},
    }


def _model_ids(payload: object) -> list[str]:
    if not isinstance(payload, dict):
        return []
    entries = payload.get("data")
    if not isinstance(entries, list):
        entries = payload.get("models")
    if not isinstance(entries, list):
        return []
    ids: list[str] = []
    for item in entries:
        if isinstance(item, str):
            value = item
        elif isinstance(item, dict):
            value = item.get("id") or item.get("name")
        else:
            continue
        if isinstance(value, str) and value.strip() and value.strip() not in ids:
            ids.append(value.strip())
    return ids[:200]


def probe_models(base_url: str, api_key: str) -> dict[str, Any]:
    """仅服务商明确提供 /models 时使用；不支持时提示手动填写模型名称。"""
    from model.factory import build_http_client

    url = base_url.rstrip("/") + "/models"
    try:
        with build_http_client(MODELS_TIMEOUT_SECONDS) as client:
            response = client.get(
                url,
                headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
            )
    except httpx.TimeoutException:
        return {"ok": False, "models": [], "message": "获取模型列表超时；可以手动填写模型名称。"}
    except httpx.RequestError:
        return {"ok": False, "models": [], "message": "无法连接该服务获取模型列表；可以手动填写模型名称。"}
    status = response.status_code
    if status in (301, 302, 303, 307, 308):
        return {"ok": False, "models": [], "message": "服务地址返回重定向，已拒绝跟随；请填写最终 Base URL。"}
    if status == 401:
        return {"ok": False, "models": [], "message": "获取模型列表认证失败（HTTP 401），请检查 API Key。"}
    if status in (404, 405, 501):
        return {"ok": False, "models": [], "message": "该服务商未提供模型列表接口；请手动填写模型名称。"}
    if status == 429:
        return {"ok": False, "models": [], "message": "获取模型列表被限流（HTTP 429），请稍后再试或手动填写。"}
    if status >= 500:
        return {"ok": False, "models": [], "message": f"服务商暂时异常（HTTP {status}）；可以手动填写模型名称。"}
    if status != 200:
        return {"ok": False, "models": [], "message": f"获取模型列表失败（HTTP {status}）；可以手动填写模型名称。"}
    try:
        payload = response.json()
    except ValueError:
        return {"ok": False, "models": [], "message": "模型列表响应不是有效 JSON；请手动填写模型名称。"}
    ids = _model_ids(payload)
    if not ids:
        return {"ok": False, "models": [], "message": "服务商未返回可识别的模型列表；请手动填写模型名称。"}
    return {"ok": True, "models": ids, "message": f"获取到 {len(ids)} 个模型；选择后仍需测试连接。"}


def probe_imap(host: str, port: int, username: str, password: str, mailbox: str) -> dict[str, Any]:
    """最小只读 IMAP 登录与文件夹可访问性检测；不拉取邮件、不调用模型。"""
    from career.mail.imap_provider import ImapMailProvider
    from career.mail.models import MailAccountConfig

    try:
        account = MailAccountConfig(
            account_id="settings-probe",
            host=host,
            port=port,
            use_ssl=True,
            mailbox=mailbox,
        )
        provider = ImapMailProvider(
            account,
            username=username,
            password=password,
            timeout=IMAP_TIMEOUT_SECONDS,
        )
        ok, message = provider.probe_mailbox(mailbox)
    except Exception as exc:
        return {
            "ok": False,
            "message": f"邮箱连接检测失败（{type(exc).__name__}）。",
            "details": {"host": host, "port": port, "mailbox": mailbox},
        }
    return {
        "ok": bool(ok),
        "message": message,
        "details": {"host": host, "port": port, "mailbox": mailbox},
    }


def probe_offerdao(api_key: str) -> dict[str, Any]:
    """一次最小搜索页请求验证鉴权与在线服务；不登记岗位、不改收藏。"""
    from pydantic import SecretStr

    from career.jobs.offerdao import OfferDaoProvider

    try:
        provider = OfferDaoProvider(
            api_key=SecretStr(api_key),
            timeout=OFFERDAO_TIMEOUT_SECONDS,
        )
        ok, message = provider.probe()
    except Exception as exc:
        return {
            "ok": False,
            "message": f"OfferDao 连接检测失败（{type(exc).__name__}）。",
            "details": {},
        }
    return {"ok": bool(ok), "message": message, "details": {}}


def _mysql_error_message(exc: BaseException) -> str:
    code = None
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int):
        code = args[0]
    if code == 1045:
        return "MySQL 认证失败（用户名或密码错误）。"
    if code == 1049:
        return "MySQL 目标数据库不存在。"
    if code in (1044, 1142):
        return "MySQL 用户权限不足，无法访问或检查目标数据库。"
    if code in (2003, 2005, 2013):
        return "无法连接 MySQL 服务（地址不可达或端口未开放）。"
    if code is not None:
        return f"MySQL 连接或查询失败（错误码 {code}）。"
    return f"MySQL 连接检测失败（{type(exc).__name__}）。"


def _row_value(row: Any, index: int, key: str) -> Any:
    if isinstance(row, dict):
        return row.get(key)
    return row[index]


def _schema_base_details(required_count: int, required_column_count: int) -> dict[str, Any]:
    return {
        "missing_tables": [],
        "missing_columns": [],
        "column_type_mismatches": [],
        "nullability_mismatches": [],
        "index_mismatches": [],
        "foreign_key_mismatches": [],
        "required_count": required_count,
        "required_column_count": required_column_count,
        "existing_count": 0,
        "connected": False,
        "schema_contract_verified": False,
        "write_permission_verified": False,
        "write_permission": "unverified",
    }


def probe_mysql(
    host: str,
    port: int,
    user: str,
    password: str,
    database: str,
    *,
    check_schema: bool = False,
) -> dict[str, Any]:
    """只读连接检测（SELECT 1）与 DDL 约定的表/字段/索引/外键校验；不执行 DDL。

    只读元数据验证不能证明业务写入权限，结果中明确标记 write_permission_verified=False。
    """
    import pymysql

    contract = None
    required_count = 0
    required_column_count = 0
    if check_schema:
        try:
            contract = load_schema_contract()
            required_count = len(contract)
            required_column_count = sum(len(table.columns) for table in contract.values())
        except SchemaContractError:
            details = _schema_base_details(0, 0)
            details.update({"schema_contract_available": False, "check_schema": True})
            return {
                "ok": False,
                "message": "无法读取数据库结构约定文件，不能验证必要表结构；未保存也未判定目标可用。",
                "details": details,
            }
    connection = None
    failed_details = _schema_base_details(required_count, required_column_count)
    failed_details["check_schema"] = check_schema
    try:
        connection = pymysql.connect(
            host=host,
            port=port,
            user=user,
            password=password,
            database=database,
            charset="utf8mb4",
            connect_timeout=MYSQL_TIMEOUT_SECONDS,
            read_timeout=MYSQL_TIMEOUT_SECONDS,
            write_timeout=MYSQL_TIMEOUT_SECONDS,
            autocommit=True,
        )
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
            if not check_schema:
                details = dict(failed_details)
                details.update({"connected": True, "check_schema": False})
                return {
                    "ok": True,
                    "message": "数据库连接成功；业务写入权限未验证。",
                    "details": details,
                }
            cursor.execute(
                "SELECT TABLE_NAME FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'"
            )
            existing = {
                str(_row_value(row, 0, "TABLE_NAME")).lower()
                for row in (cursor.fetchall() or [])
                if _row_value(row, 0, "TABLE_NAME")
            }
            cursor.execute(
                "SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE "
                "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE()"
            )
            column_rows = list(cursor.fetchall() or [])
            cursor.execute(
                "SELECT TABLE_NAME, INDEX_NAME, NON_UNIQUE, SEQ_IN_INDEX, COLUMN_NAME "
                "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = DATABASE() "
                "ORDER BY TABLE_NAME, INDEX_NAME, SEQ_IN_INDEX"
            )
            index_rows = list(cursor.fetchall() or [])
            cursor.execute(
                "SELECT TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME, ORDINAL_POSITION, "
                "REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME "
                "FROM information_schema.KEY_COLUMN_USAGE "
                "WHERE TABLE_SCHEMA = DATABASE() AND REFERENCED_TABLE_NAME IS NOT NULL "
                "ORDER BY TABLE_NAME, CONSTRAINT_NAME, ORDINAL_POSITION"
            )
            foreign_key_rows = list(cursor.fetchall() or [])
            issues = validate_mysql_schema(
                contract, existing, column_rows, index_rows, foreign_key_rows,
            )
            details = _schema_base_details(required_count, required_column_count)
            details.update({
                "missing_tables": issues["missing_tables"],
                "missing_columns": issues["missing_columns"],
                "column_type_mismatches": issues["column_type_mismatches"],
                "nullability_mismatches": issues["nullability_mismatches"],
                "index_mismatches": issues["index_mismatches"],
                "foreign_key_mismatches": issues["foreign_key_mismatches"],
                "existing_count": len(existing),
                "connected": True,
                "check_schema": True,
                "schema_contract_available": True,
                "schema_contract_verified": not any(issues.values()),
                "write_permission_verified": False,
                "write_permission": "unverified",
            })
            if any(issues.values()):
                parts: list[str] = []
                labels = (
                    ("missing_tables", "缺少表"),
                    ("missing_columns", "缺少字段"),
                    ("column_type_mismatches", "字段类型不一致"),
                    ("nullability_mismatches", "字段可空性不一致"),
                    ("index_mismatches", "主键/索引不一致"),
                    ("foreign_key_mismatches", "外键不一致"),
                )
                for key, label in labels:
                    if issues[key]:
                        parts.append(f"{label} {len(issues[key])} 项")
                message = "数据库连接成功，但表结构校验未通过：" + "、".join(parts) + "；业务写入权限未验证。"
                if issues["missing_tables"]:
                    message += " 缺少表：" + "、".join(issues["missing_tables"][:5]) + "。"
                return {"ok": False, "message": message, "details": details}
            return {
                "ok": True,
                "message": (
                    f"数据库连接成功；只读结构校验通过（{required_count} 张表、{required_column_count} 个字段、"
                    "主键/索引/外键一致）；业务写入权限未验证。"
                ),
                "details": details,
            }
    except pymysql.MySQLError as exc:
        return {"ok": False, "message": _mysql_error_message(exc), "details": failed_details}
    except Exception as exc:
        return {
            "ok": False,
            "message": f"MySQL 连接检测失败（{type(exc).__name__}）。",
            "details": failed_details,
        }
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass

__all__ = [
    "EMBEDDING_TEST_TEXT",
    "required_mysql_tables",
    "probe_chat",
    "probe_embedding",
    "probe_models",
    "probe_imap",
    "probe_offerdao",
    "probe_mysql",
]