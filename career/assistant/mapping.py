"""把八个真实 Agent 工具的 ToolResult 映射为前端可验证的结构化结果块。

映射只读取工具返回的 data 与 message，不猜测模型自然语言中的业务事实。"""
from __future__ import annotations

from typing import Any, Callable

RECRUIT_TYPE_LABELS = {
    "intern": "实习",
    "campus": "校招",
    "social": "社招",
    "full_time": "全职",
    "part_time": "兼职",
    "other": "其他",
}
FRESHNESS_LABELS = {
    "recent": "近期观测",
    "stale": "招聘信息可能已过期",
    "not_seen": "最近一次采集未重现",
    "unknown": "时效未知",
}
JOB_STATUS_LABELS = {
    "listed": "来源仍登记",
    "closed": "来源已关闭",
    "expired": "来源已过期",
    "unknown": "来源未说明",
}

TOOL_META: dict[str, dict[str, str]] = {
    "search_jobs": {
        "label": "岗位搜索",
        "icon": "search",
        "description": "按关键词、城市与招聘类型查询真实岗位来源；不读取简历，不返回完整 JD。",
    },
    "match_jobs": {
        "label": "简历匹配核对",
        "icon": "resume",
        "description": "使用当前会话已确认简历做确定性硬条件与偏好核对；不调用模型。",
    },
    "explain_job_match": {
        "label": "AI 匹配解释",
        "icon": "sparkles",
        "description": "将已授权简历与岗位发送给外部模型，解释需结合证据人工核对。",
    },
    "check_schedule_conflicts": {
        "label": "日程冲突检查",
        "icon": "calendar",
        "description": "只读检查已有日程之间的重叠或缓冲冲突，不创建或修改日程。",
    },
    "find_free_slots": {
        "label": "空闲时段查询",
        "icon": "calendar",
        "description": "只读查询扣除日程与缓冲后的实际空闲区间，不修改日程。",
    },
    "generate_material": {
        "label": "材料草稿生成",
        "icon": "resume",
        "description": "使用独立的材料生成授权生成草稿；不确认、不发送、不投递。",
    },
    "list_mail_events": {
        "label": "招聘邮件事件核对",
        "icon": "email",
        "description": "只读本地已识别的招聘邮件事件摘要，不访问邮箱或修改事件。",
    },
    "list_applications": {
        "label": "投递记录核对",
        "icon": "application",
        "description": "只读本地模拟投递记录摘要，不创建投递、不推进状态、不发送材料。",
    },
}

FALLBACK_META = {
    "label": "后端工具",
    "icon": "sparkles",
    "description": "由真实 Agent 调用的后端工具。",
}


def tool_meta(name: str) -> dict[str, str]:
    return TOOL_META.get(name, FALLBACK_META)


def build_tool_block(
    call_id: str,
    name: str,
    *,
    status: str,
    summary: str,
    error: str | None = None,
    result_status: str | None = None,
) -> dict:
    meta = tool_meta(name)
    block = {
        "id": f"tool-{call_id}",
        "type": "tool",
        "toolCallId": call_id,
        "name": meta["label"],
        "icon": meta["icon"],
        "description": meta["description"],
        "status": status,
        "summary": summary,
    }
    if error:
        block["error"] = error
    if result_status:
        block["resultStatus"] = result_status
    return block


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(item for item in values if item))


def _location(job_lookup: Callable[[str], Any] | None, identity: str) -> str:
    if job_lookup is None:
        return ""
    try:
        job = job_lookup(identity)
    except Exception:
        return ""
    cities = getattr(job, "cities", None)
    return "、".join(str(city) for city in cities) if cities else ""


def _criterion_requirement(item: dict) -> str:
    """展示用的岗位要求；招聘类型的枚举值译成中文，原文仍在原始工具返回中。"""
    requirement = str(item.get("requirement") or item.get("kind") or "").strip()
    if str(item.get("kind") or "") == "recruit_type" and requirement:
        parts = requirement.replace("，", "、").replace(",", "、").split("、")
        mapped = [RECRUIT_TYPE_LABELS.get(part.strip(), part.strip()) for part in parts if part.strip()]
        if mapped:
            requirement = "、".join(mapped)
    return requirement


def _match_item(
    match: dict,
    *,
    job_lookup: Callable[[str], Any] | None = None,
    extra_basis: list[str] | None = None,
    extra_checks: list[str] | None = None,
) -> dict:
    criteria = match.get("criteria") or []
    requirements = _unique([
        _criterion_requirement(item)
        for item in criteria
    ])
    basis: list[str] = []
    checks: list[str] = []
    for item in criteria:
        verdict = item.get("verdict")
        requirement = _criterion_requirement(item)
        reason = str(item.get("reason") or "").strip()
        text = f"{requirement}：{reason}" if reason else requirement
        if verdict == "pass":
            if text:
                basis.append(text)
        else:
            label = item.get("verdict_label") or ("信息不足，待核实" if verdict == "unknown" else "明确不符合")
            checks.append(f"{label}：{text}" if text else str(label))
    hard_note = str(match.get("hard_pass_note") or "").strip()
    if hard_note:
        basis.insert(0, hard_note)
    for item in match.get("gaps") or []:
        text = str(item or "").strip()
        if not text:
            continue
        # criteria 已经逐项展示过的 UNKNOWN / FAIL 解释不重复显示；保留数据时效等其他提示。
        if text.startswith("[待确认] ") or text.startswith("[明确不符合] "):
            continue
        if text.startswith("[数据时效]"):
            text = "招聘信息时效：" + text[len("[数据时效]"):].strip()
        checks.append(text)
    for item in match.get("preference_mismatches") or []:
        preference = str(item.get("preference") or "").strip()
        actual = str(item.get("actual") or "").strip()
        if preference or actual:
            checks.append(f"偏好差异：{preference or '未命名偏好'}（实际：{actual or '未提供'}）")
    if extra_basis:
        basis.extend(extra_basis)
    if extra_checks:
        checks.extend(extra_checks)
    if not basis:
        basis = ["工具未返回明确通过的硬性条件"]
    if not checks:
        checks = ["仍需核对岗位原文件、截止日期与招聘方最新要求"]
    identity = str(match.get("identity") or "")
    return {
        "id": identity or f"match-{match.get('title', '')}",
        "title": str(match.get("title") or "未命名岗位"),
        "company": str(match.get("company") or "未提供公司"),
        "location": _location(job_lookup, identity) or "地点未返回",
        "skills": requirements,
        "basis": _unique(basis),
        "checks": _unique(checks),
    }


def _job_matches_block(
    block_id: str,
    data: dict,
    *,
    title: str = "岗位匹配结果",
    job_lookup: Callable[[str], Any] | None = None,
) -> dict | None:
    matches = data.get("matches") or []
    if not isinstance(matches, list):
        return None
    items = [_match_item(item, job_lookup=job_lookup) for item in matches if isinstance(item, dict)]
    if not items:
        return None
    hard_fail = int(data.get("hard_fail_count") or 0)
    return {
        "id": block_id,
        "type": "job_matches",
        "eyebrow": "结构化结果 · 真实工具",
        "title": title,
        "badge": f"{len(items)} 个岗位 · 存在硬性不符" if hard_fail else f"{len(items)} 个岗位 · 未发现硬性不符",
        "badgeVariant": "rose" if hard_fail else "teal",
        "items": items,
        "note": "以上为确定性匹配工具返回的真实依据；「未发现明确不符合的硬条件」不代表完全匹配。",
    }


def _search_block(block_id: str, result: dict) -> dict | None:
    data = result.get("data") or {}
    jobs = data.get("jobs") or []
    if not isinstance(jobs, list):
        return None
    items = []
    for job in jobs:
        if not isinstance(job, dict):
            continue
        lines = [f"来源：{job.get('source_label') or job.get('source') or '未提供'}"]
        if job.get("cities"):
            lines.append("城市：" + "、".join(str(city) for city in job["cities"]))
        if job.get("recruit_types"):
            lines.append(
                "招聘类型："
                + "、".join(RECRUIT_TYPE_LABELS.get(str(item), str(item)) for item in job["recruit_types"])
            )
        status_code = str(job.get("status") or "")
        freshness_code = str(job.get("freshness") or "")
        lines.append(
            f"状态：{JOB_STATUS_LABELS.get(status_code, status_code or '未提供')}"
            f" · 数据时效：{FRESHNESS_LABELS.get(freshness_code, freshness_code or '未提供')}"
        )
        if job.get("deadline"):
            lines.append(f"截止日期：{job['deadline']}")
        items.append({
            "id": str(job.get("identity") or f"job-{len(items)}"),
            "title": str(job.get("title") or "未命名岗位"),
            "subtitle": str(job.get("company") or "未提供公司"),
            "lines": lines,
        })
    if not items:
        return {
            "id": block_id,
            "type": "structured_result",
            "eyebrow": "结构化结果 · 真实工具",
            "title": "岗位搜索结果",
            "badge": "无返回岗位",
            "badgeVariant": "secondary",
            "items": [],
            "emptyMessage": result.get("summary") or "本次查询没有返回岗位。",
            "note": result.get("message") or result.get("summary") or "",
        }
    partial = bool(data.get("is_partial"))
    note = str(result.get("summary") or "")
    if result.get("message"):
        note += " " + str(result["message"])
    return {
        "id": block_id,
        "type": "structured_result",
        "eyebrow": "结构化结果 · 真实工具",
        "title": "岗位搜索结果",
        "badge": f"{len(items)} 个岗位" + (" · 部分来源失败" if partial else ""),
        "badgeVariant": "amber" if partial else "brand",
        "items": items,
        "note": note.strip(),
    }


def _schedule_conflicts_block(block_id: str, result: dict) -> dict | None:
    data = result.get("data") or {}
    raw_conflicts = data.get("conflicts") or []
    conflicts = []
    for index, item in enumerate(raw_conflicts):
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        first = str(item.get("first_item_id") or "未知日程")
        second = str(item.get("second_item_id") or "未知日程")
        if kind == "overlap":
            title = "已有日程时间重叠"
            time_range = f"{item.get('overlap_start') or '未提供'} 至 {item.get('overlap_end') or '未提供'}（重叠 {item.get('overlap_seconds') or 0} 秒）"
        else:
            title = "已有日程缓冲不足"
            time_range = (
                f"{item.get('gap_start') or '未提供'} 至 {item.get('gap_end') or '未提供'}"
                f"（实际间隔 {item.get('gap_seconds') or 0} 秒，要求缓冲 "
                f"{item.get('required_buffer_seconds') or 0} 秒，不足 {item.get('buffer_shortfall_seconds') or 0} 秒）"
            )
        conflicts.append({
            "id": f"conflict-{index}-{first}-{second}",
            "title": title,
            "items": [f"日程记录：{first}", f"日程记录：{second}"],
            "timeRange": time_range,
            "suggestion": "仅报告冲突事实。请人工核对是否需要调整；系统不会自动修改任何日程。",
        })
    has_conflict = bool(data.get("has_conflict")) or bool(conflicts)
    return {
        "id": block_id,
        "type": "schedule_conflicts",
        "eyebrow": "结构化结果 · 真实工具",
        "title": "日程冲突检查",
        "badge": f"{data.get('conflict_count', len(conflicts))} 处冲突" if has_conflict else "未发现冲突",
        "badgeVariant": "rose" if has_conflict else "teal",
        "conflicts": conflicts,
        "emptyMessage": "" if has_conflict else str(result.get("summary") or "未发现已有日程之间的冲突。"),
        "note": "未发现冲突只表示已有日程之间没有重叠或缓冲不足，不代表窗口空闲或可以安排新日程。",
    }


def _free_slots_block(block_id: str, result: dict) -> dict | None:
    data = result.get("data") or {}
    raw_slots = data.get("slots") or []
    slots = [
        {
            "id": f"slot-{index}",
            "start": str(item.get("start") or ""),
            "end": str(item.get("end") or ""),
            "durationSeconds": int(item.get("duration_seconds") or 0),
        }
        for index, item in enumerate(raw_slots)
        if isinstance(item, dict)
    ]
    count = int(data.get("slot_count") or len(slots))
    window = data.get("window") or {}
    window_text = f"查询窗口：{window.get('start', '未提供')} 至 {window.get('end', '未提供')}" if window else ""
    return {
        "id": block_id,
        "type": "schedule_conflicts",
        "eyebrow": "结构化结果 · 真实工具",
        "title": "日程空闲时间",
        "badge": f"{count} 个可用时段" if count else "无可用时段",
        "badgeVariant": "teal" if count else "secondary",
        "conflicts": [],
        "slots": slots,
        "windowText": window_text,
        "emptyMessage": "" if count else str(result.get("summary") or "没有满足条件的空闲时段。"),
        "note": "空闲时段来自日程工具的确定性计算；系统不会自动创建、移动或删除任何日程。",
    }


def _material_block(block_id: str, result: dict) -> dict | None:
    data = result.get("data") or {}
    draft = data.get("draft") or {}
    if not isinstance(draft, dict) or not draft.get("content"):
        return None
    factual_basis = []
    for fact in data.get("facts") or []:
        if not isinstance(fact, dict):
            continue
        statement = str(fact.get("statement") or "").strip()
        evidence = str(fact.get("evidence") or "").strip()
        field = str(fact.get("resume_field") or "").strip()
        if not statement:
            continue
        if evidence:
            factual_basis.append(f"{statement}（依据：{evidence}）")
        elif field:
            factual_basis.append(f"{statement}（简历字段：{field}）")
        else:
            factual_basis.append(statement)
    items_to_verify: list[str] = []
    for hint in data.get("placeholder_hints") or []:
        if hint:
            items_to_verify.append(f"占位待补全：{hint}")
    for claim in data.get("unsupported_claims") or []:
        if isinstance(claim, dict) and claim.get("statement"):
            items_to_verify.append(f"无依据断言：{claim['statement']}")
    if not items_to_verify:
        items_to_verify = ["请逐项核对草稿内容与事实依据后再决定是否使用"]
    if not factual_basis:
        factual_basis = ["工具未返回可核验的简历事实依据，请谨慎核对草稿"]
    return {
        "id": block_id,
        "type": "material_draft",
        "eyebrow": "结构化结果 · 真实工具",
        "title": "材料草稿结果",
        "badge": "草稿 · 未确认",
        "badgeVariant": "amber",
        "materialType": str(data.get("material_type_label") or data.get("material_type") or "材料草稿"),
        "version": f"v{data.get('record_revision', 0)} · {data.get('material_type_label') or '草稿'}",
        "factualBasis": factual_basis,
        "itemsToVerify": items_to_verify,
        "preview": str(draft.get("content") or ""),
        "note": str(result.get("summary") or "草稿由真实材料工具生成，尚未确认、导出或用于投递。"),
    }


def _applications_block(block_id: str, result: dict) -> dict | None:
    data = result.get("data") or {}
    applications = data.get("applications") or []
    items = []
    for app in applications:
        if not isinstance(app, dict):
            continue
        lines = [f"状态：{app.get('status_label') or app.get('status') or '未提供'}"]
        if app.get("cities"):
            lines.append("城市：" + "、".join(str(city) for city in app["cities"]))
        lines.append(f"更新时间：{app.get('updated_at') or '未提供'}")
        items.append({
            "id": str(app.get("application_id") or f"application-{len(items)}"),
            "title": str(app.get("job_title") or "未命名岗位"),
            "subtitle": str(app.get("company") or "未提供公司"),
            "lines": lines,
        })
    return {
        "id": block_id,
        "type": "structured_result",
        "eyebrow": "结构化结果 · 真实工具",
        "title": "投递记录（本地模拟）",
        "badge": f"{len(items)} 条记录" if items else "没有记录",
        "badgeVariant": "brand" if items else "secondary",
        "items": items,
        "emptyMessage": "" if items else str(result.get("summary") or "没有符合条件的投递记录。"),
        "note": "以上为本地业务记录；submitted 等状态仅代表本地模拟记录，不代表已向招聘平台真实投递。",
    }


def _mail_events_block(block_id: str, result: dict) -> dict | None:
    data = result.get("data") or {}
    events = data.get("events") or []
    items = []
    for event in events:
        if not isinstance(event, dict):
            continue
        lines = [
            f"类型：{event.get('event_type') or '未提供'} · 状态：{event.get('status_label') or event.get('status') or '未提供'}",
            f"公司/岗位：{event.get('company') or '未提供'} / {event.get('position') or '未提供'}",
            f"事件时间：{event.get('event_time') or '未提供'} · 截止：{event.get('deadline') or '未提供'}",
        ]
        if event.get("warnings"):
            lines.append("核对提示：" + "；".join(str(item) for item in event["warnings"]))
        items.append({
            "id": str(event.get("event_id") or f"mail-event-{len(items)}"),
            "title": str(event.get("company") or "未提供公司") + " · " + str(event.get("position") or "未提供岗位"),
            "subtitle": str(event.get("status_label") or event.get("status") or ""),
            "lines": lines[2:],
        })
    needs_review = int(data.get("needs_review_count") or 0)
    return {
        "id": block_id,
        "type": "structured_result",
        "eyebrow": "结构化结果 · 真实工具",
        "title": "招聘邮件事件",
        "badge": (f"含 {needs_review} 条待核对" if needs_review else f"{len(items)} 条已识别事件") if items else "没有事件",
        "badgeVariant": "amber" if needs_review else ("brand" if items else "secondary"),
        "items": items,
        "emptyMessage": "" if items else str(result.get("summary") or "没有符合条件的招聘邮件事件。"),
        "note": "仅展示本地已识别的招聘邮件事件摘要，不等同于已确认事实；不会访问邮箱或修改事件、日程。",
    }


def structured_blocks_for_tool(
    tool_name: str,
    result: dict,
    *,
    call_id: str,
    job_lookup: Callable[[str], Any] | None = None,
) -> list[dict]:
    """返回零个或一个真实结构化结果块；仅使用工具返回的 data。"""
    status = result.get("status")
    if status in ("denied", "unavailable"):
        return []
    data = result.get("data") or {}
    block_id = f"result-{call_id}"
    block: dict | None = None
    if tool_name == "search_jobs":
        block = _search_block(block_id, result)
    elif tool_name == "match_jobs":
        block = _job_matches_block(block_id, data, job_lookup=job_lookup)
    elif tool_name == "explain_job_match":
        match = data.get("match")
        if isinstance(match, dict):
            analysis = data.get("analysis") or {}
            extra_basis: list[str] = []
            extra_checks: list[str] = []
            if isinstance(analysis, dict):
                if analysis.get("summary"):
                    extra_basis.append(f"模型解释摘要：{analysis['summary']}")
                for point in analysis.get("match_points") or []:
                    if isinstance(point, dict):
                        extra_basis.append(f"{point.get('subject') or '匹配点'}：{point.get('claim') or ''}")
                for gap in analysis.get("gaps") or []:
                    if isinstance(gap, dict):
                        extra_checks.append(f"差距核对：{gap.get('skill') or '未命名技能'}：{gap.get('note') or ''}")
                for advice in analysis.get("advice") or []:
                    if isinstance(advice, dict):
                        extra_checks.append(f"建议：{advice.get('action') or ''}（{advice.get('rationale') or ''}）")
            for issue in data.get("issues") or []:
                extra_checks.append(f"校验提示：{issue}")
            item = _match_item(match, job_lookup=job_lookup, extra_basis=extra_basis, extra_checks=extra_checks)
            has_analysis = isinstance(analysis, dict) and bool(analysis.get("summary"))
            status_label = data.get("status_label") or data.get("status") or "未分析"
            block = {
                "id": block_id,
                "type": "job_matches",
                "eyebrow": "结构化结果 · 真实工具",
                "title": "AI 匹配解释",
                "badge": "已完成分析 · 待核对" if has_analysis else status_label,
                "badgeVariant": "amber" if has_analysis else "secondary",
                "items": [item],
                "note": str(data.get("message") or "AI 解释不改变确定性硬条件判定，也不代表完全匹配。"),
            }
    elif tool_name == "check_schedule_conflicts":
        block = _schedule_conflicts_block(block_id, result)
    elif tool_name == "find_free_slots":
        block = _free_slots_block(block_id, result)
    elif tool_name == "generate_material":
        block = _material_block(block_id, result)
    elif tool_name == "list_applications":
        block = _applications_block(block_id, result)
    elif tool_name == "list_mail_events":
        block = _mail_events_block(block_id, result)
    return [block] if block is not None else []


__all__ = [
    "FALLBACK_META",
    "TOOL_META",
    "build_tool_block",
    "structured_blocks_for_tool",
    "tool_meta",
]