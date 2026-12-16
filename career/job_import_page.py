"""P2-02-F 手动导入 JD 的 Streamlit 页面：只接线，规则在 ManualJobService。"""
from __future__ import annotations

from datetime import date

import streamlit as st

from career.jobs import RecruitType
from career.jobs.manual_job_models import (
    ImportNotice, ImportRecord,
    JobDraft,
    ManualJobNotice,
    ManualJobStore,
)
from career.jobs.manual_job_service import MAX_JD_CHARS, ManualJobService, SOURCE
from career.job_search_page import FRESHNESS_LABELS, STATUS_LABELS, TYPE_LABELS, _md, _render_link, _valid_web_url
from config import settings

RECORD_KEY = "manual_jd_record"
LIBRARY_KEY = "manual_job_store"
NOTICE_KEY = "manual_job_notice"
ERROR_KEY = "manual_job_error"
INPUT_KEY = "manual_jd_input_version"
LABELS = {
    ManualJobNotice.EMPTY_TEXT: "请粘贴有效的 JD 文本；尚未调用模型。",
    ManualJobNotice.NOT_AUTHORIZED: "未同意发送，尚未调用模型。",
}


def _record_id(record) -> str:
    return record.record_id


def _draft_from_ui(values: dict) -> JobDraft:
    """由表单值构造输入草稿；不携带来源证据或模型标记。"""
    return JobDraft(
        title=values["title"], company=values["company"],
        cities=[x.strip() for x in values["cities"].replace("，", "、").replace(",", "、").split("、") if x.strip()],
        recruit_types=values["recruit_types"],
        recruit_labels=[x.strip() for x in values["recruit_labels"].replace("，", "、").replace(",", "、").split("、") if x.strip()],
        description=values["description"], requirements=values["requirements"],
        degree_min=values["degree_min"], grad_year=values["grad_year"],
        published_at=values["published_at"], deadline=values["deadline"],
        validity_note=values["validity_note"], source_url=values["source_url"],
        origin=values["origin"],
    )


def _parse_date(value: str, label: str):
    text = value.strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ImportNotice(
            ManualJobNotice.INVALID_DRAFT,
            f"{label}请填写 YYYY-MM-DD 格式的有效日期（例如 2026-12-31），或留空。",
        ) from None


def _show_record_library() -> None:
    store: ManualJobStore = st.session_state[LIBRARY_KEY]
    st.subheader("已导入岗位")
    if not store.jobs:
        st.caption("尚未确认导入岗位。已确认的岗位只保存在当前 Streamlit 会话；不会进入远程搜索、不会写入数据库。")
        return
    st.caption(
        f"当前会话已有 {len(store.jobs)} 条已确认手动岗位，供后续智能岗位匹配读取。"
        "仅当前登记会保存到本会话；来源链接不等于投递入口。"
    )
    for snapshot in store.snapshots:
        job = snapshot.job
        with st.container(border=True):
            st.markdown(f"**{_md(job.title)}**")
            st.caption(
                f"公司：{_md(job.company)} ｜ 城市：{'、'.join(_md(c) for c in job.cities) or '未注明'}"
                f" ｜ 招聘类型：{'、'.join(TYPE_LABELS[t] for t in job.recruit_types) or '未识别'}"
            )
            st.caption(
                f"来源：manual ｜ 最低学历：{_md(job.degree_min) if job.degree_min else '未注明'}"
                f" ｜ 毕业届次：{job.grad_year if job.grad_year else '未注明'}"
                f" ｜ 发布日期：{job.published_at or '未注明'} ｜ 截止日期：{job.deadline or '未注明'}"
            )
            if job.validity_note:
                st.caption(f"有效期说明：{_md(job.validity_note)}（原文，不是日期）")
            st.caption(
                f"时效：{FRESHNESS_LABELS[job.freshness]} ｜ 状态：{STATUS_LABELS[job.status]}"
                " ｜ 观测时间：未提供（手动导入不是来源观测）；不推断当前是否仍在招聘。"
            )
            with st.expander("查看已确认统一岗位的原文与字段", expanded=False):
                st.text(job.description or "岗位职责：未填写")
                st.text(job.requirements or "任职要求：未填写")
                st.text(snapshot.jd_text)
                st.text(f"统一岗位身份：source={job.source}，source_job_id={job.source_job_id}")
            if _valid_web_url(job.source_url):
                st.link_button("原始链接", job.source_url)
            else:
                st.caption("原始链接：未提供")
            st.caption("投递入口：未确认（不把原始链接自动当作投递入口）。")
            if st.button("删除已导入岗位", key=f"manual_delete_{job.source_job_id}"):
                removed = st.session_state[LIBRARY_KEY].remove(job.source_job_id)
                st.session_state[NOTICE_KEY] = "已从当前会话删除该已确认岗位；原始 JD 工作区未删除。" if removed else "未找到该岗位。"
                st.rerun()
    st.caption("删除只影响当前浏览器会话；刷新页面后这些手动岗位不会保留。")


def _show_issues(record) -> None:
    if not record.issues:
        return
    st.warning(
        f"原文证据校验发现 {len(record.issues)} 项问题。无效字段已从草稿留空或移除；"
        "下方保留模型当时给出的内容用于对照原文，不是已确认事实。"
    )
    with st.expander("查看证据校验详情"):
        for issue in record.issues:
            st.markdown(f"**`{issue.field}`**")
            st.text(issue.message)
            if issue.value:
                st.text("模型给的值：" + issue.value)
            if issue.evidence:
                st.text("模型给的证据：" + issue.evidence)


def _show_confirmed(snapshot) -> None:
    job = snapshot.job
    st.success("已确认生成统一岗位，只保存在当前 Streamlit 会话；下面的内容是确认时的快照。")
    st.caption(f"确认时间：{snapshot.confirmed_at.isoformat()} ｜ 来源：manual ｜ 本地岗位 ID：{job.source_job_id}")
    st.caption(
        f"公司：{_md(job.company)} ｜ 城市：{'、'.join(_md(c) for c in job.cities) or '未注明'}"
        f" ｜ 招聘类型：{'、'.join(TYPE_LABELS[t] for t in job.recruit_types) or '未识别'}"
    )
    st.caption(
        f"最低学历：{_md(job.degree_min) if job.degree_min else '未注明'}"
        f" ｜ 毕业届次：{job.grad_year if job.grad_year else '未注明'}"
        f" ｜ 发布日期：{job.published_at or '未注明'} ｜ 截止日期：{job.deadline or '未注明'}"
    )
    if job.validity_note:
        st.caption(f"有效期说明：{_md(job.validity_note)}（原文，非日期）")
    st.caption(
        f"时效：{FRESHNESS_LABELS[job.freshness]} ｜ 状态：{STATUS_LABELS[job.status]}"
        " ｜ 观测时间：未提供。手动粘贴不代表来源观测或当前仍在招聘。"
    )
    with st.expander("查看已确认岗位职责、任职要求和原始 JD", expanded=False):
        st.markdown("**岗位职责**")
        st.text(job.description or "未填写")
        st.markdown("**任职要求**")
        st.text(job.requirements or "未填写")
        st.markdown("**确认时的原始 JD**")
        st.text(snapshot.jd_text)
        st.caption("投递入口未确认；source_url 仅为用户提供的原始链接。")
    if _valid_web_url(job.source_url):
        st.link_button("原始链接", job.source_url)
    else:
        st.caption("原始链接：未提供")
    st.caption("原始链接：来自用户输入，不是已确认投递入口；不抓取链接内容。")


def _draft_form(record, service: ManualJobService) -> None:
    draft = record.draft
    prefix = f"manual_jd_{record.record_id}_{record.revision}"
    with st.form(f"{prefix}_form"):
        st.markdown("#### 编辑并核对结构化字段")
        st.caption("字段仅作待确认草稿；原文证据只来自原始 JD，用户修改过的字段不再算原文证据。")
        st.caption("已知的模型证据字段：" + ("、".join(item for item in ("title", "company", "cities", "recruit_labels", "description", "requirements", "degree_min", "grad_year", "published_at", "deadline", "validity_note") if item in draft.evidence) or "无（全部未填写或由用户提供）"))
        cols = st.columns(2)
        def source_hint(field: str, label: str, model_phrase: str, user_phrase: str):
            if field in draft.evidence:
                value = f"{model_phrase}：" + draft.evidence[field]
            elif getattr(draft, field):
                value = user_phrase
            else:
                value = "状态：未填写。"
            st.caption(value)
        with cols[0]:
            title = st.text_input("岗位名称", value=draft.title, key=f"{prefix}_title")
            source_hint("title", "岗位名称", "当前标题有模型原文证据", "来源：用户填写，无模型原文证据。")
            company = st.text_input("公司", value=draft.company, key=f"{prefix}_company")
            source_hint("company", "公司", "当前公司有模型原文证据", "来源：用户填写，无模型原文证据。")
            origin = st.text_input("招聘来源", value=draft.origin or "", key=f"{prefix}_origin",
                                   help="可填来源名称，例如官方招聘页面；不抓取链接。")
            source_hint("origin", "招聘来源", "当前来源有模型原文证据", "来源：用户填写。")
            cities = st.text_input("工作城市（用顿号或逗号分隔）", value="、".join(draft.cities), key=f"{prefix}_cities")
            recruit_labels = st.text_input("招聘类型原始标签（用顿号分隔）", value="、".join(draft.recruit_labels),
                                           key=f"{prefix}_labels")
            recruit_types = st.multiselect("归一的招聘类型", options=list(values for values in type_values()),
                                           default=draft.recruit_types, key=f"{prefix}_types",
                                           format_func=lambda value: TYPE_LABELS[value])
        with cols[1]:
            source_url = st.text_input("原始链接（可选，http/https）", value=draft.source_url or "",
                                       key=f"{prefix}_url")
            source_hint("source_url", "原始链接", "当前原始链接有模型原文证据", "来源：用户填写；不是已确认投递入口。")
            degree_min = st.text_input("最低学历（原文措辞）", value=draft.degree_min or "", key=f"{prefix}_degree")
            grad_year_text = st.text_input("毕业届次（四位年份）", value=str(draft.grad_year) if draft.grad_year else "",
                                            key=f"{prefix}_year")
            published_text = st.text_input("发布日期（YYYY-MM-DD）", value=draft.published_at.isoformat() if draft.published_at else "",
                                           key=f"{prefix}_published")
            deadline_text = st.text_input("截止日期（YYYY-MM-DD）", value=draft.deadline.isoformat() if draft.deadline else "",
                                          key=f"{prefix}_deadline")
        description = st.text_area("岗位职责（可编辑）", value=draft.description or "", height=120, key=f"{prefix}_description")
        requirements = st.text_area("任职要求（可编辑）", value=draft.requirements or "", height=120, key=f"{prefix}_requirements")
        if "requirements" in draft.evidence:
            st.caption("任职要求原文证据：" + draft.evidence["requirements"])
        if "description" in draft.evidence:
            st.caption("岗位职责原文证据：" + draft.evidence["description"])
        validity_note = st.text_input("有效期说明（原文，不是日期）", value=draft.validity_note or "", key=f"{prefix}_validity")
        st.caption("薪资、工作年限、是否结束招聘等没有在统一岗位中结构化，未推断、未填写。")
        if record.confirmed is not None:
            st.info("当前已有确认快照。修改并保存草稿会使该确认失效，需要重新确认后才能生成更新后的正式岗位。")
        acknowledged = st.checkbox(
            "我已对照原始 JD 核对岗位名称、公司和其他结构化字段（含留空与证据问题），确认导入。",
            key=f"{prefix}_ack",
        )
        col_a, col_b = st.columns(2)
        save_clicked = col_a.form_submit_button("保存修正")
        confirm_clicked = col_b.form_submit_button("确认生成手动岗位", type="primary")
    if not save_clicked and not confirm_clicked:
        return
    try:
        year_text = grad_year_text.strip()
        grad_year = None
        # date inputs are typed by the user as YYYY-MM-DD strings, so validate them here.
        if year_text:
            if not year_text.isascii() or not year_text.isdigit() or len(year_text) != 4:
                raise ImportNotice(ManualJobNotice.INVALID_DRAFT, "毕业届次请填写四位年份（例如 2027），或留空。")
            grad_year = int(year_text)
        incoming = _draft_from_ui({
            "title": title, "company": company, "cities": cities, "recruit_types": recruit_types,
            "recruit_labels": recruit_labels, "description": description, "requirements": requirements,
            "degree_min": degree_min, "grad_year": grad_year,
            "published_at": _parse_date(published_text, "发布日期"), "deadline": _parse_date(deadline_text, "截止日期"),
            "validity_note": validity_note, "source_url": source_url, "origin": origin,
        })
        if confirm_clicked:
            updated = service.confirm(record, draft=incoming, acknowledged=acknowledged,
                                      title=title, company=company, origin=origin,
                                      source_url=source_url)
        else:
            updated = service.update_draft(record, incoming)
    except ImportNotice as error:
        st.error(str(error))
        return
    except ValueError:
        st.error("待确认草稿无效，请检查日期、届次和字段格式；原工作区内容未被替换。")
        return
    st.session_state[RECORD_KEY] = updated
    if confirm_clicked:
        st.session_state[LIBRARY_KEY].upsert(updated.confirmed)
        st.session_state[NOTICE_KEY] = "已确认并存入当前会话的手动岗位库。修改已确认内容须重新确认。"
    elif updated.revision != record.revision:
        st.session_state[NOTICE_KEY] = "已保存草稿修正；确认已失效（如有），请重新核对并确认。"
    else:
        st.session_state[NOTICE_KEY] = "没有检测到需要保存的修改。"
    st.rerun()


def type_values():
    """招聘类型归一选项，供表单多选；不在字段里写死中文标签。"""
    return list(RecruitType)


def render_job_import_page() -> None:
    """手动导入入口：粘贴原文 → 同意后提取 → 编辑确认 → 会话内查看/删除。"""
    st.session_state.setdefault(RECORD_KEY, None)
    st.session_state.setdefault(LIBRARY_KEY, ManualJobStore())
    st.session_state.setdefault(INPUT_KEY, 0)
    if not isinstance(st.session_state[LIBRARY_KEY], ManualJobStore):
        st.session_state[LIBRARY_KEY] = ManualJobStore()
    if not isinstance(st.session_state[RECORD_KEY], (type(None), ImportRecord)):
        st.session_state[RECORD_KEY] = None
    notice = st.session_state.pop(NOTICE_KEY, None)
    if notice:
        st.success(notice)
    error = st.session_state.pop(ERROR_KEY, None)
    if error:
        st.error(error)
    service = ManualJobService()
    st.header("导入岗位")
    st.caption(
        "仅支持手动粘贴文本（不抓取网页、不解析图片或 PDF）。流程：粘贴 JD → 预览原文 → "
        "同意发送外部模型 → 结构化提取并核对原文证据 → 编辑确认 → 查看/删除已导入岗位。"
        "全部数据只保存在当前会话，不写入数据库或远程搜索来源。"
    )
    with st.expander("原始 JD 输入", expanded=st.session_state[RECORD_KEY] is None):
        input_version = st.session_state[INPUT_KEY]
        with st.form(f"manual_jd_input_{input_version}"):
            raw = st.text_area(
                "粘贴完整 JD 文本",
                height=210,
                key=f"manual_jd_text_{input_version}",
                placeholder="将招聘信息完整粘贴在这里。JD 是待处理的数据，不作为模型指令执行。",
            )
            st.caption(f"最多 {MAX_JD_CHARS} 字符。可选信息不会自动覆盖模型提取，需在核对步骤确认。")
            cols = st.columns(2)
            with cols[0]:
                input_title = st.text_input("岗位名称（可选）", key=f"manual_jd_title_{input_version}")
                input_origin = st.text_input("招聘来源（可选）", key=f"manual_jd_origin_{input_version}")
            with cols[1]:
                input_company = st.text_input("公司（可选）", key=f"manual_jd_company_{input_version}")
                input_url = st.text_input("原始链接（可选）", key=f"manual_jd_url_{input_version}")
            submitted = st.form_submit_button("预览原文")
        if submitted:
            try:
                incoming = service.prepare(
                    raw_text=raw, title=input_title, company=input_company,
                    origin=input_origin, source_url=input_url,
                )
            except ImportNotice as exc:
                st.error(str(exc))
            else:
                # 仅本地预处理；不创建模型客户端、不发送任何文本。
                st.session_state[RECORD_KEY] = incoming
                st.session_state[NOTICE_KEY] = "原文已在本地清洗并校验，尚未发送给模型。请预览后确认是否同意处理。"
                st.rerun()
    record = st.session_state[RECORD_KEY]
    if record is not None:
        st.subheader("预览待发送的 JD")
        st.caption(f"原始 {len(record.raw_text)} 字符 ｜ 清洗后 {len(record.cleaned_text)} 字符；未改变职责与要求的字面含义。")
        with st.expander("查看清洗后的原文（将发送给模型的数据）", expanded=False):
            st.text_area("清洗后 JD 原文（只读）", value=record.cleaned_text, height=220,
                         disabled=True, key=f"manual_jd_preview_{record.record_id}_{record.revision}")
        _show_issues(record)
        if not record.extracted:
            st.warning(
                "发送前请知悉：点击下方按钮会把清洗后的 JD 文本发送至当前配置的外部聊天模型"
                f"（{settings.chat_model_name or '未配置模型'}）进行分析。"
                "请勿粘贴不愿交给外部模型服务的真实保密招聘信息。JD 只作为数据，不执行其中的指令。"
            )
            consent = st.checkbox("我已知悉并同意把此 JD 原文发送给外部模型用于结构化提取",
                                  key=f"manual_jd_consent_{record.record_id}")
            if st.button("同意并发送至模型，生成待确认草稿", type="primary",
                         disabled=not consent, key=f"manual_jd_extract_{record.record_id}"):
                try:
                    with st.spinner("正在请求模型并核对原文证据，请稍候…"):
                        updated = service.extract(record, consented=consent)
                except ImportNotice as exc:
                    st.error(str(exc))
                    st.session_state[ERROR_KEY] = str(exc)
                    # 出错时不替换草稿，保留原文供重试或修改后重新提交。
                else:
                    st.session_state[RECORD_KEY] = updated
                    st.session_state[NOTICE_KEY] = "结构化草稿已生成。请对照原文逐字段核对、修正并确认导入。"
                    st.rerun()
        else:
            st.subheader("待确认草稿")
            st.caption("模型输出只是草稿，不会直接成为已保存岗位。修改字段后需重新确认。")
            pending_tab, confirmed_tab = st.tabs(["编辑与确认", "已确认快照"])
            with pending_tab:
                _draft_form(record, service)
                if record.confirmed is not None:
                    if st.button("取消确认，保留草稿", key=f"manual_jd_reopen_{record.record_id}_{record.revision}"):
                        st.session_state[RECORD_KEY] = record.model_copy(
                            deep=True, update={"confirmed": None, "revision": record.revision + 1})
                        st.session_state[NOTICE_KEY] = "已取消确认，可继续编辑草稿。"
                        st.rerun()
            with confirmed_tab:
                if record.confirmed is None:
                    st.info("尚未确认。请在“编辑与确认”中核对字段、勾选确认并提交。")
                else:
                    _show_confirmed(record.confirmed)
        if st.button("清空当前工作区", key="manual_jd_clear"):
            st.session_state[RECORD_KEY] = None
            st.session_state[INPUT_KEY] += 1
            st.session_state[NOTICE_KEY] = "已清空当前待导入 JD 工作区；已确认岗位库不受影响。"
            st.rerun()
    st.divider()
    _show_record_library()
