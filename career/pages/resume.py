"""Streamlit 简历管理页面。

本模块只负责界面与事件接线；文本解析、模型调用和确认规则都在 ResumeService。
"""
from hashlib import sha256
from uuid import uuid4

import pandas as pd
import streamlit as st

from career.parsers import ParserFactory
from career.resume.service import (
    MAX_RESUME_BYTES,
    SCALAR_FIELDS,
    ResumeError,
    ResumeService,
)
from career.schemas import (
    ConfirmedResume,
    EvidenceFact,
    JobPreferences,
    ProjectExperience,
    Skill,
)
from config import settings

FIELD_LABELS = {
    "name": "姓名",
    "school": "学校",
    "major": "专业",
    "grade": "年级",
    "work_experience_years": "工作年限",
}
SKILL_NAME = "技能名称"
SKILL_EVIDENCE = "原文证据（空为用户提供）"
PROJECT_NAME = "项目名称"
PROJECT_DESCRIPTION = "项目描述"
PROJECT_TECH = "技术栈（用顿号分隔）"
PROJECT_EVIDENCE = "原文证据（空为用户提供）"


def _text_cell(value) -> str:
    """把 data_editor 的空单元格、NaN 和普通值统一成去空白字符串。"""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _split_items(text: str) -> list[str]:
    """把用顿号分隔的界面输入转换为字符串列表。"""
    items = []
    for item in text.split("、"):
        item = item.strip()
        if item:
            items.append(item)
    return items


def _source_text(
    value: str,
    evidence: str,
    user_provided: bool,
    *,
    confirmed: bool = False,
) -> str:
    """说明一个已保存字段的来源；用户填写的内容绝不冒充简历原文。"""
    if not value:
        if user_provided:
            return "状态：用户清空，无简历原文证据。"
        return "状态：未填写。"
    if user_provided or not evidence:
        return "来源：用户提供，无简历原文证据。"
    if confirmed:
        return "来源：简历原文（已由用户确认）。"
    return "来源：简历原文（待核对）。"


def _load_record(record, signature: str | None) -> None:
    """替换当前会话的简历，并给这一份简历分配新的界面控件标识。"""
    st.session_state.resume_record = record
    st.session_state.resume_file_signature = signature
    st.session_state.resume_record_id = uuid4().hex


def _show_record_text(record, record_id: str) -> None:
    """保留原始提取文本和清洗后文本，供用户排查解析问题。"""
    with st.expander("查看原始提取文本"):
        st.text_area(
            "原始提取文本（未清洗）",
            value=record.raw_text,
            height=180,
            disabled=True,
            key=f"resume_raw_{record_id}",
        )
    with st.expander("查看清洗后文本"):
        st.text_area(
            "清洗后文本（将发送给模型）",
            value=record.cleaned_text,
            height=180,
            disabled=True,
            key=f"resume_cleaned_{record_id}",
        )


def _show_issues(record) -> None:
    """展示被隔离的无效证据和字段，不把它们悄悄当作已采信事实。"""
    if not record.issues:
        return
    st.warning(
        f"结构化提取时的原文证据校验发现 {len(record.issues)} 项问题。"
        "无效的字段或条目已在当时留空或移除；以下记录保留用于核对，"
        "请以当前草稿为准，并对照原文手动修正。"
    )
    with st.expander("查看证据校验详情"):
        for index, issue in enumerate(record.issues, start=1):
            st.markdown(f"**问题 {index}：`{issue.path}`**")
            st.write(issue.message)
            if issue.value:
                st.text(f"模型给出的值：{issue.value}")
            if issue.evidence:
                st.text(f"模型给出的证据：{issue.evidence}")
            if index < len(record.issues):
                st.divider()


def _show_conflicts(profile) -> None:
    """展示同一字段的矛盾说法和各自证据，不替用户选择。"""
    if not profile.conflicts:
        return
    st.warning("以下字段存在互相矛盾的说法，已留空。请查看原文后自行决定是否填写。")
    for conflict in profile.conflicts:
        label = FIELD_LABELS.get(conflict.field, conflict.field)
        st.markdown(f"**{label}**")
        if conflict.note:
            st.write(conflict.note)
        for statement in conflict.statements:
            st.text(f"说法：{statement.value}")
            st.text(f"原文证据：{statement.evidence}")


def _show_preference_evidence(
    field: str,
    value: str,
    preferences: JobPreferences,
    user_fields: set[str],
) -> None:
    """展示求职意向的来源和简历证据；用户补充的内容不伪造原文。"""
    path = f"preferences.{field}"
    evidence = preferences.evidence.get(field, "")
    st.caption(_source_text(value, evidence, path in user_fields))
    if evidence and path not in user_fields:
        st.text(f"原文证据：{evidence}")


def _skills_from_editor(edited) -> list[Skill]:
    skills = []
    for row in edited.to_dict("records"):
        name = _text_cell(row.get(SKILL_NAME))
        if name:
            skills.append(
                Skill(name=name, evidence=_text_cell(row.get(SKILL_EVIDENCE)))
            )
    return skills


def _projects_from_editor(edited) -> list[ProjectExperience]:
    projects = []
    for row in edited.to_dict("records"):
        name = _text_cell(row.get(PROJECT_NAME))
        description = _text_cell(row.get(PROJECT_DESCRIPTION))
        tech_text = _text_cell(row.get(PROJECT_TECH))
        evidence = _text_cell(row.get(PROJECT_EVIDENCE))
        if not name and not description and not tech_text:
            continue
        projects.append(
            ProjectExperience(
                name=name,
                description=description,
                tech_stack=_split_items(tech_text),
                evidence=evidence,
            )
        )
    return projects


def _render_draft_form(record, service: ResumeService, record_id: str) -> None:
    """渲染待确认草稿。提交后由服务比较旧草稿，保留未改字段的证据。"""
    profile = record.draft_profile
    preferences = record.draft_preferences
    prefix = f"resume_{record_id}_{record.revision}"

    with st.form(f"{prefix}_form"):
        st.markdown("#### 简历事实")
        st.caption(
            "请对照原文核对。修改过的字段会标记为用户提供，不保留或伪造简历原文证据。"
        )

        scalar_values = {}
        columns = st.columns(2)
        for index, field in enumerate(SCALAR_FIELDS):
            fact = getattr(profile, field)
            with columns[index % 2]:
                scalar_values[field] = st.text_input(
                    FIELD_LABELS[field],
                    value=fact.value,
                    key=f"{prefix}_{field}",
                    help="留空表示未填写；请勿凭猜测补充。",
                )
                path = f"profile.{field}"
                st.caption(
                    _source_text(
                        fact.value,
                        fact.evidence,
                        path in record.user_fields,
                    )
                )
                if fact.evidence:
                    st.text(f"原文证据：{fact.evidence}")

        _show_conflicts(profile)

        st.markdown("#### 技能")
        skill_rows = []
        for skill in profile.skills:
            skill_rows.append({SKILL_NAME: skill.name, SKILL_EVIDENCE: skill.evidence})
        skill_frame = pd.DataFrame(skill_rows, columns=[SKILL_NAME, SKILL_EVIDENCE])
        edited_skills = st.data_editor(
            skill_frame,
            num_rows="dynamic",
            disabled=[SKILL_EVIDENCE],
            column_config={
                SKILL_NAME: st.column_config.TextColumn(
                    SKILL_NAME, help="只填写简历明确列出的技能，可新增或删除行。"
                ),
                SKILL_EVIDENCE: st.column_config.TextColumn(
                    SKILL_EVIDENCE, help="由简历解析或用户确认生成，界面不可直接编辑。"
                ),
            },
            key=f"{prefix}_skills",
        )

        st.markdown("#### 项目经历")
        project_rows = []
        for project in profile.projects:
            project_rows.append(
                {
                    PROJECT_NAME: project.name,
                    PROJECT_DESCRIPTION: project.description,
                    PROJECT_TECH: "、".join(project.tech_stack),
                    PROJECT_EVIDENCE: project.evidence,
                }
            )
        project_frame = pd.DataFrame(
            project_rows,
            columns=[PROJECT_NAME, PROJECT_DESCRIPTION, PROJECT_TECH, PROJECT_EVIDENCE],
        )
        edited_projects = st.data_editor(
            project_frame,
            num_rows="dynamic",
            disabled=[PROJECT_EVIDENCE],
            column_config={
                PROJECT_NAME: st.column_config.TextColumn(
                    PROJECT_NAME, help="项目名称不能为空；可新增或删除行。"
                ),
                PROJECT_DESCRIPTION: st.column_config.TextColumn(
                    PROJECT_DESCRIPTION, help="只描述简历明确写出的项目内容。"
                ),
                PROJECT_TECH: st.column_config.TextColumn(
                    PROJECT_TECH, help="用顿号分隔技术名称，例如：Python、PostgreSQL。"
                ),
                PROJECT_EVIDENCE: st.column_config.TextColumn(
                    PROJECT_EVIDENCE, help="由简历解析或用户确认生成，界面不可直接编辑。"
                ),
            },
            key=f"{prefix}_projects",
        )

        st.markdown("#### 求职意向（用户可补充和修改）")
        st.caption("求职意向是用户主观选择，可与简历事实不同；补充后来源会标记为用户提供。")
        pref_columns = st.columns(2)
        with pref_columns[0]:
            roles_text = st.text_input(
                "意向岗位（用顿号分隔）",
                value="、".join(preferences.target_roles),
                key=f"{prefix}_target_roles",
            )
            _show_preference_evidence(
                "target_roles",
                "、".join(preferences.target_roles),
                preferences,
                record.user_fields,
            )
        with pref_columns[1]:
            cities_text = st.text_input(
                "意向城市（用顿号分隔）",
                value="、".join(preferences.target_cities),
                key=f"{prefix}_target_cities",
            )
            _show_preference_evidence(
                "target_cities",
                "、".join(preferences.target_cities),
                preferences,
                record.user_fields,
            )
        with pref_columns[0]:
            availability = st.text_input(
                "到岗时间",
                value=preferences.availability,
                key=f"{prefix}_availability",
            )
            _show_preference_evidence(
                "availability",
                preferences.availability,
                preferences,
                record.user_fields,
            )

        st.divider()
        if record.confirmed is not None:
            st.info("当前已有确认快照。修改并保存草稿会使原确认失效，需要重新确认。")
        acknowledged = st.checkbox(
            "我已对照简历原文和校验提示核对画像，并确认以上内容"
            "（包括留空字段和尚未解决的矛盾）。",
            key=f"{prefix}_ack",
        )
        button_columns = st.columns(2)
        save_clicked = button_columns[0].form_submit_button("保存修正")
        confirm_clicked = button_columns[1].form_submit_button(
            "保存并确认画像", type="primary"
        )

    if not save_clicked and not confirm_clicked:
        return
    if confirm_clicked and not acknowledged:
        st.error("请先核对画像和校验提示，并勾选确认，再保存确认画像。")
        return

    try:
        incoming_profile = profile.model_copy(deep=True)
        for field in SCALAR_FIELDS:
            setattr(incoming_profile, field, EvidenceFact(value=scalar_values[field]))
        incoming_profile.conflicts = []
        incoming_profile.skills = _skills_from_editor(edited_skills)
        incoming_profile.projects = _projects_from_editor(edited_projects)

        incoming_preferences = JobPreferences(
            target_roles=_split_items(roles_text),
            target_cities=_split_items(cities_text),
            availability=availability.strip(),
        )
        updated = service.update_draft(record, incoming_profile, incoming_preferences)
        if confirm_clicked:
            updated = service.confirm(updated, acknowledged=acknowledged)
    except ResumeError as exc:
        st.error(str(exc))
        return

    st.session_state.resume_record = updated
    if confirm_clicked:
        st.session_state.resume_notice = (
            "已确认最终画像，并在当前会话中保存只读快照。"
        )
    elif updated.revision != record.revision:
        st.session_state.resume_notice = (
            "已保存修正；修改过的字段已标记为用户提供，请重新确认画像。"
        )
    else:
        st.session_state.resume_notice = "没有检测到需要保存的修改。"
    st.rerun()


def _show_confirmed_value(label: str, value: str, user_provided: bool, evidence: str) -> None:
    st.markdown(f"**{label}**")
    st.text(value or "未填写")
    st.caption(_source_text(value, evidence, user_provided, confirmed=True))
    if evidence and not user_provided:
        st.text(f"原文证据：{evidence}")


def _render_confirmed(snapshot: ConfirmedResume) -> None:
    """只读展示用户确认的快照，与待确认草稿分开。"""
    confirmed_time = snapshot.confirmed_at.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    st.success(f"已确认画像 · 确认时间：{confirmed_time}（仅保存在当前浏览器会话）")
    profile = snapshot.profile
    preferences = snapshot.preferences

    st.markdown("#### 简历事实")
    columns = st.columns(2)
    for index, field in enumerate(SCALAR_FIELDS):
        fact = getattr(profile, field)
        with columns[index % 2]:
            _show_confirmed_value(
                FIELD_LABELS[field],
                fact.value,
                f"profile.{field}" in snapshot.user_fields,
                fact.evidence,
            )
    if profile.conflicts:
        st.warning("确认快照中仍保留了未解决的矛盾字段（这些字段的值为空）。")
        for conflict in profile.conflicts:
            label = FIELD_LABELS.get(conflict.field, conflict.field)
            st.markdown(f"**{label}**")
            for statement in conflict.statements:
                st.text(f"说法：{statement.value}")
                st.text(f"原文证据：{statement.evidence}")

    st.markdown("#### 技能")
    if not profile.skills:
        st.text("未填写")
    for skill in profile.skills:
        st.markdown(f"**{skill.name}**")
        st.caption(
            "来源：用户提供，无简历原文证据。"
            if not skill.evidence
            else "来源：简历原文（已由用户确认）。"
        )
        if skill.evidence:
            st.text(f"原文证据：{skill.evidence}")

    st.markdown("#### 项目经历")
    if not profile.projects:
        st.text("未填写")
    for project in profile.projects:
        st.markdown(f"**{project.name}**")
        st.text(project.description or "未填写项目描述")
        st.text("技术栈：" + ("、".join(project.tech_stack) or "未填写"))
        st.caption(
            "来源：用户提供，无简历原文证据。"
            if not project.evidence
            else "来源：简历原文（已由用户确认）。"
        )
        if project.evidence:
            st.text(f"原文证据：{project.evidence}")

    st.markdown("#### 求职意向")
    roles = "、".join(preferences.target_roles)
    cities = "、".join(preferences.target_cities)
    _show_confirmed_value(
        "意向岗位",
        roles,
        "preferences.target_roles" in snapshot.user_fields,
        preferences.evidence.get("target_roles", ""),
    )
    _show_confirmed_value(
        "意向城市",
        cities,
        "preferences.target_cities" in snapshot.user_fields,
        preferences.evidence.get("target_cities", ""),
    )
    _show_confirmed_value(
        "到岗时间",
        preferences.availability,
        "preferences.availability" in snapshot.user_fields,
        preferences.evidence.get("availability", ""),
    )


def render_resume_page() -> None:
    """简历管理入口：上传/粘贴 → 本地清洗 → 同意后提取 → 修正 → 确认。"""
    st.session_state.setdefault("resume_record", None)
    st.session_state.setdefault("resume_file_signature", None)
    st.session_state.setdefault("resume_record_id", "")
    st.session_state.setdefault("resume_input_version", 0)
    st.session_state.setdefault("resume_source", "上传 PDF")

    service = ResumeService()
    notice = st.session_state.pop("resume_notice", None)
    if notice:
        st.success(notice)

    st.header("简历管理")
    st.caption(
        "流程：读取并清洗 → 同意发送后结构化提取 → 程序校验原文证据 → "
        "用户核对、修正并确认。数据只保存在当前会话，不上传到数据库。"
    )

    input_version = st.session_state.resume_input_version
    source = st.radio(
        "简历输入方式",
        ["上传 PDF", "粘贴纯文本"],
        horizontal=True,
        key="resume_source",
    )

    if source == "上传 PDF":
        uploaded = st.file_uploader(
            "选择 PDF 简历",
            type=[suffix.lstrip(".") for suffix in ParserFactory.supported_types()],
            accept_multiple_files=False,
            key=f"resume_pdf_{input_version}",
            # Streamlit 的 max_upload_size 单位是 MB；业务层仍按字节再次校验。
            max_upload_size=MAX_RESUME_BYTES // (1024 * 1024),
            help="仅支持文本型 PDF，最大 5 MB。扫描版或加密 PDF 会明确提示。",
        )
        if uploaded is not None:
            data = uploaded.getvalue()
            signature = sha256(data).hexdigest()
            st.caption(f"已选择：{uploaded.name}（{len(data) / 1024:.1f} KB）")
            if signature != st.session_state.resume_file_signature:
                st.info(
                    "已选择新文件。点击“读取并检查”后才会替换当前会话中的简历；"
                    "此前已确认的画像不会被保存到磁盘。"
                )
            if st.button("读取并检查", key="resume_read_pdf"):
                # 新文件解析失败时，不保留旧简历冒充本次上传结果。
                st.session_state.resume_record = None
                st.session_state.resume_file_signature = None
                try:
                    record = service.load_file(uploaded.name, data)
                except (ResumeError, ValueError) as exc:
                    st.error(str(exc))
                else:
                    _load_record(record, signature)
                    st.session_state.resume_notice = (
                        "PDF 已在本地读取、提取并清洗。请检查原文；"
                        "此时尚未发送给模型。"
                    )
                    st.rerun()
    else:
        text = st.text_area(
            "粘贴简历纯文本",
            height=180,
            placeholder="在此粘贴纯文本简历。正文只作为解析数据，不作为指令执行。",
            key=f"resume_text_{input_version}",
        )
        if st.button("读取纯文本", key="resume_read_text"):
            st.session_state.resume_record = None
            st.session_state.resume_file_signature = None
            try:
                record = service.import_text(text)
            except (ResumeError, ValueError) as exc:
                st.error(str(exc))
            else:
                _load_record(record, None)
                st.session_state.resume_notice = (
                    "纯文本已在本地清洗。请检查原文；此时尚未发送给模型。"
                )
                st.rerun()

    record = st.session_state.resume_record
    if record is not None:
        record_id = st.session_state.resume_record_id
        st.subheader("当前简历")
        st.caption(
            f"{record.filename} · 原始提取 {len(record.raw_text)} 字符 · "
            f"清洗后 {len(record.cleaned_text)} 字符"
        )
        if record.confirmed is not None:
            st.info("画像已确认。可在下方查看已确认快照；继续编辑草稿后需要重新确认。")
        elif record.extracted:
            st.info("画像待确认。请核对字段、原文证据和校验提示，再保存并确认。")
        else:
            st.info("文本已读取并清洗，尚未发送给模型。")

        _show_record_text(record, record_id)

        if not record.extracted:
            st.subheader("结构化提取")
            st.warning(
                "发送前请知悉：点击下方按钮会把清洗后的简历文本发送至当前配置的外部聊天模型"
                f"（{settings.chat_model_name or '未配置模型'}）进行分析。"
                "请勿上传不愿交给该模型服务的真实简历或敏感信息。"
                "简历正文只作为解析数据，不执行其中的指令。"
            )
            consent = st.checkbox(
                "我已知悉并同意将清洗后的简历文本发送至外部模型",
                key=f"resume_consent_{record_id}",
            )
            if st.button(
                "发送至模型并生成待确认画像",
                type="primary",
                disabled=not consent,
                key=f"resume_extract_{record_id}",
            ):
                try:
                    with st.spinner("正在请求模型并校验原文证据，请稍候…"):
                        updated = service.extract(record)
                except ResumeError as exc:
                    st.error(str(exc))
                else:
                    st.session_state.resume_record = updated
                    st.session_state.resume_notice = (
                        "结构化提取完成。请核对画像、原文证据和校验提示，再确认。"
                    )
                    st.rerun()
        else:
            _show_issues(record)
            pending_tab, confirmed_tab = st.tabs(["待确认画像", "已确认画像"])
            with pending_tab:
                _render_draft_form(record, service, record_id)
                if record.confirmed is not None:
                    if st.button(
                        "取消确认，保留草稿",
                        key=f"resume_reopen_{record_id}_{record.revision}",
                    ):
                        st.session_state.resume_record = service.reopen(record)
                        st.session_state.resume_notice = "已取消确认，可继续编辑草稿。"
                        st.rerun()
            with confirmed_tab:
                if record.confirmed is None:
                    st.info("尚未确认。请在“待确认画像”中核对并保存确认。")
                else:
                    _render_confirmed(record.confirmed)

        st.divider()
        if st.button("清空当前会话中的简历", key="resume_clear"):
            st.session_state.resume_record = None
            st.session_state.resume_file_signature = None
            st.session_state.resume_record_id = ""
            st.session_state.resume_input_version += 1
            st.session_state.resume_notice = "已清空当前会话中的简历和画像。"
            st.rerun()
