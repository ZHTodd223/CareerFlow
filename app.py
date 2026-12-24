"""本机单用户页面：保留聊天，并增加独立的简历管理入口。"""
from uuid import uuid4

import streamlit as st

from agent.react_agent import ReactAgent
from career.application_page import render_application_page
from career.business_state import get_business_services
from career.business_state import collect_session_jobs
from career.business_state import get_schedule_repository, get_schedule_service
from career.job_import_page import render_job_import_page
from career.job_search_page import render_job_search_page
from career.mail_page import render_mail_page
from career.materials_page import render_materials_page
from career.planning_page import planning_page
from career.resume_page import render_resume_page
from career.review_page import render_review_page
from career.schedule_page import render_schedule_page
from config import settings
from memory.conversation import Conversation

# 侧边栏授权勾选框的键。**每个对话一个独立键**：勾选状态绑定到
# "对话 ID + 简历确认时间"，因此切换对话不会继承别的对话的授权，
# 重新确认简历后旧勾选也不再对应当前画像。
CONSENT_KEY_PREFIX = "chat_consent"
# 日程数据授权独立于简历画像授权：按对话隔离，不绑定简历版本，也不读取简历授权。
SCHEDULE_CONSENT_KEY_PREFIX = "schedule_consent"
# 邮件事件数据授权独立于 B4 邮件页对单封邮件的识别授权；按对话隔离。
MAIL_EVENT_CONSENT_KEY_PREFIX = "mail_event_consent"
# 材料生成授权独立于匹配/解释授权，并绑定"对话 + 简历确认时间"。
MATERIAL_CONSENT_KEY_PREFIX = "material_consent"
# 投递记录数据授权独立于简历/材料/日程/邮件事件授权；按对话隔离。
APPLICATION_CONSENT_KEY_PREFIX = "application_consent"


def _consent_key(session: str, confirmed_at) -> str:
    """授权勾选框的键：同一对话、同一份已确认画像才复用同一个勾选状态。

    ``confirmed_at`` 参与键名，是为了让"重新确认简历"得到一个新的勾选状态
    —— 旧授权自然失效，不需要额外清理逻辑。
    """
    stamp = confirmed_at.isoformat() if confirmed_at is not None else "none"
    return f"{CONSENT_KEY_PREFIX}:{session}:{stamp}"


def _schedule_consent_key(session: str) -> str:
    """日程数据授权键：只按对话隔离，不绑定简历版本。"""
    return f"{SCHEDULE_CONSENT_KEY_PREFIX}:{session}"


def _current_mail_scope() -> str:
    """当前生效邮箱配置的来源作用域；配置不可用时返回空串。"""
    try:
        from career.mail.settings import MailSettings, mail_source_scope

        return mail_source_scope(MailSettings())
    except Exception:
        return ""


def _mail_event_consent_key(session: str) -> str:
    """邮件事件数据授权键：按"对话 + 邮箱账户/文件夹/来源版本"隔离。

    切换邮箱配置后得到新键，旧勾选状态不再生效，必须重新查看并授权。
    """
    return f"{MAIL_EVENT_CONSENT_KEY_PREFIX}:{session}:{_current_mail_scope() or 'unconfigured'}"


def _material_consent_key(session: str, confirmed_at) -> str:
    """材料生成授权键：同一对话、同一份已确认画像才复用勾选状态。"""
    stamp = confirmed_at.isoformat() if confirmed_at is not None else "none"
    return f"{MATERIAL_CONSENT_KEY_PREFIX}:{session}:{stamp}"


def _application_consent_key(session: str) -> str:
    """投递记录数据授权键：只按对话隔离，不复用其它授权。"""
    return f"{APPLICATION_CONSENT_KEY_PREFIX}:{session}"


def _sync_tool_context(agent: ReactAgent, session: str) -> None:
    """把应用层可信状态同步到当前对话的工具上下文。

    这些事只由这里做，工具与模型都无法代劳：

    1. **已确认画像**：从简历页面的会话状态读取 ``record.confirmed``。
       工具不接受模型提供的 ``ConfirmedResume``，只认这里写入的那一份。
    2. **简历授权**：从当前对话、当前简历版本对应的勾选框读取。授权记录的是
       "哪一份画像被允许使用"，画像版本变化后自动失效。
    3. **授权复位**：画像被取消确认或重新确认后，把工具侧授权撤掉，并把旧勾选
       状态从 ``session_state`` 移除，避免界面上仍显示为已授权。
    4. **独立的日程数据授权**：按当前对话自己的日程授权勾选同步，不读取简历授权，
       也不受简历确认/重新确认影响。
    5. **独立的材料生成授权**：按"当前对话 + 当前简历确认时间"同步；不读取匹配/解释
       授权，重新确认简历后旧材料授权失效并需要重新勾选。
    6. **独立的邮件事件数据授权**：按当前对话自己的邮件事件授权勾选同步；不复用邮件页
       单封邮件识别授权，也不受简历/日程/材料授权影响。
    7. **独立的投递记录数据授权**：按当前对话自己的投递记录授权勾选同步；不复用
       简历、材料、日程或邮件事件授权，也不受简历确认状态影响。

    这段代码每次脚本重跑都会执行，因此取消确认简历后工具会立刻看不到画像。
    """
    state = agent.session_state(session)

    # 已确认的手动岗位与搜索结果一样是当前会话的统一 Job；把手动岗位同步进对话的
    # 可信岗位存储，让既有 match_jobs / explain_job_match 能用 manual:<uuid> 匹配。
    # 只做内存会话对象接线，不改匹配规则、不新增来源适配器。
    manual_jobs = [job for job in collect_session_jobs() if job.source == "manual"]
    if manual_jobs:
        state.remember_jobs(manual_jobs)

    # 日程数据授权独立于简历画像授权：无论有没有简历，都按本对话自己的勾选同步。
    if st.session_state.get(_schedule_consent_key(session)) is True:
        state.grant_schedule_consent()
    else:
        state.revoke_schedule_consent()

    # 邮件事件数据授权独立于单封邮件识别授权、简历授权、日程授权与材料授权。
    mail_scope = _current_mail_scope()
    current_mail_key = _mail_event_consent_key(session)
    for old_key in [
        k
        for k in st.session_state
        if k.startswith(f"{MAIL_EVENT_CONSENT_KEY_PREFIX}:{session}:")
        and k != current_mail_key
    ]:
        st.session_state.pop(old_key, None)
    if st.session_state.get(current_mail_key) is True and mail_scope:
        state.grant_mail_event_consent(mail_scope)
    else:
        state.revoke_mail_event_consent()

    # 投递记录数据授权独立于简历/材料/日程/邮件事件授权，按当前对话同步。
    if st.session_state.get(_application_consent_key(session)) is True:
        state.grant_application_consent()
    else:
        state.revoke_application_consent()

    record = st.session_state.get("resume_record")
    state.confirmed_resume = getattr(record, "confirmed", None)

    if state.confirmed_resume is None:
        state.revoke_consent()
        state.revoke_material_consent()
        return

    # 画像变了（重新确认）→ 旧授权失效，并清掉旧勾选状态。
    if not state.consent_matches_resume():
        state.revoke_consent()
        for key in [k for k in st.session_state if k.startswith(f"{CONSENT_KEY_PREFIX}:{session}:")]:
            if key != _consent_key(session, state.confirmed_resume.confirmed_at):
                st.session_state.pop(key, None)

    key = _consent_key(session, state.confirmed_resume.confirmed_at)
    if st.session_state.get(key) is True:
        state.grant_consent()
    else:
        state.revoke_consent()

    # 材料生成授权独立于匹配/解释授权，并绑定当前简历版本。
    material_key = _material_consent_key(session, state.confirmed_resume.confirmed_at)
    if not state.material_consent_matches_resume():
        state.revoke_material_consent()
    for old_key in [
        k
        for k in st.session_state
        if k.startswith(f"{MATERIAL_CONSENT_KEY_PREFIX}:{session}:") and k != material_key
    ]:
        st.session_state.pop(old_key, None)
    if st.session_state.get(material_key) is True:
        state.grant_material_consent()
    else:
        state.revoke_material_consent()


def _render_tool_sidebar(agent: ReactAgent, session: str) -> None:
    """最小授权交互：复用聊天侧边栏，不新建页面。"""
    with st.sidebar:
        st.divider()
        st.caption("求职工具授权")
        state = agent.session_state(session)
        record = st.session_state.get("resume_record")
        confirmed = getattr(record, "confirmed", None)
        if confirmed is None:
            st.caption("当前对话没有已确认画像。请先在“简历管理”完成确认，岗位匹配与 AI 匹配解释才能使用。")
            st.caption("岗位搜索不需要画像，随时可用。")
        else:
            st.checkbox(
                "允许工具使用当前已确认画像（岗位匹配与 AI 匹配解释）",
                key=_consent_key(session, confirmed.confirmed_at),
                help=(
                    "勾选后 match_jobs 才会做画像匹配，explain_job_match 才会调用外部模型。"
                    "不勾选时两者都返回 denied，且不返回任何画像信息。岗位搜索不受影响。"
                ),
            )
            st.caption(
                "授权只对当前对话与当前这份已确认画像有效；新建对话或重新确认简历后需要重新授权。"
            )
            st.caption(
                "撤销授权会阻止后续工具读取画像；授权变更后旧轮次不再作为模型上下文再次发送，"
                "但仍保留在本地历史供界面查看。"
            )

            st.divider()
            st.caption("材料生成授权")
            st.checkbox(
                "允许工具生成求职材料草稿（将简历与岗位内容发送给外部模型）",
                key=_material_consent_key(session, confirmed.confirmed_at),
                help=(
                    "独立于岗位匹配与 AI 匹配解释授权。不勾选时 generate_material 返回 denied，"
                    "不调用材料服务，也不会向外部模型发送简历或岗位内容。"
                ),
            )
            st.caption(
                "材料生成授权只对当前对话与当前这份已确认画像有效；重新确认简历后旧授权失效，需要重新授权。"
            )
            st.caption(
                "本阶段只生成草稿，不自动确认、不发送邮件、不投递岗位。"
            )
            st.caption(
                "撤销材料生成授权会阻止后续生成；授权变更后旧轮次不再作为模型上下文再次发送，"
                "但本地草稿与历史仍保留。"
            )

        st.divider()
        st.caption("日程工具授权")
        st.checkbox(
            "允许工具使用当前对话的日程数据（冲突检查与空闲查询）",
            key=_schedule_consent_key(session),
            help=(
                "独立于简历画像授权。不勾选时 check_schedule_conflicts 与 "
                "find_free_slots 返回 denied，且不读取任何日程信息。"
            ),
        )
        st.caption(
            "日程授权只对当前对话有效；当前对话尚未接入真实日程仓储时，日程工具会返回 unavailable。"
        )
        st.caption(
            "撤销日程授权会阻止后续工具读取日程；授权变更后旧轮次不再作为模型上下文再次发送。"
        )

        st.divider()
        st.caption("邮件事件工具授权")
        st.checkbox(
            "允许工具查询招聘邮件事件摘要（将本地已识别的招聘事件发送给外部模型）",
            key=_mail_event_consent_key(session),
            help=(
                "独立于邮件页对单封邮件的识别授权。不勾选时 list_mail_events 返回 denied，"
                "不打开或读取事件数据库。仅查询本地已识别事件摘要，不同步邮箱、不触发识别。"
            ),
        )
        st.caption(
            "邮件事件授权只对当前对话有效，与邮件页单封邮件识别授权、日程授权、简历授权互不替代。"
        )
        st.caption(
            "工具只读已识别事件摘要（不含完整邮件正文、地址或凭据）；本阶段不修改邮件或日程、"
            "不发送邮件，不自动登记或改期。"
        )
        st.caption(
            "撤销邮件事件授权会阻止后续工具读取；授权变更后旧轮次不再作为模型上下文再次发送。"
        )

        st.divider()
        st.caption("投递记录工具授权")
        st.checkbox(
            "允许工具查询当前对话的投递记录摘要（将本地投递数据发送给外部模型）",
            key=_application_consent_key(session),
            help=(
                "独立于简历、材料、日程与邮件事件授权。不勾选时 list_applications 返回 denied，"
                "不查询投递业务服务。仅只读本地模拟投递记录摘要，不创建投递、不推进状态、不发送材料或邮件。"
            ),
        )
        st.caption(
            "投递记录授权只对当前对话有效，与简历、材料、日程、邮件事件授权互不替代。"
        )
        st.caption(
            "submitted 等状态仅为本地业务记录，不代表已向招聘平台真实投递。"
        )
        st.caption(
            "撤销投递记录授权会阻止后续查询；授权变更后旧轮次不再作为模型上下文再次发送。"
        )


def chat_page():
    """原有聊天页：会话选择只决定加载哪段历史。"""
    st.title("职序 · CareerFlow")
    # Streamlit 在交互后重新执行脚本，session_state 用来保存当前浏览器的选择和 Agent。
    store = Conversation()
    sessions = store.sessions("local")
    if "current" not in st.session_state:
        # 首次访问选择文件中最后出现的会话，没有历史则使用 default。
        if sessions:
            session_ids = list(sessions.keys())
            last_session_id = session_ids[-1]
            st.session_state.current = last_session_id
        else:
            st.session_state.current = "default"
    if st.sidebar.button("新建对话"):
        st.session_state.current = uuid4().hex

    session_items = list(sessions.items())
    for session_id, turns in reversed(session_items):
        button_label = turns[0]["question"][:20]
        if st.sidebar.button(button_label, key=session_id):
            st.session_state.current = session_id

    current = st.session_state.current
    for turn in sessions.get(current, []):
        st.chat_message("user").write(turn["question"])
        st.chat_message("assistant").write(turn["answer"])

    try:
        if "agent" not in st.session_state:
            # 只在当前浏览器会话首次使用时创建模型和工具；日程与投递工具注入与页面共享的服务/仓储。
            business_services = get_business_services()
            st.session_state.agent = ReactAgent(
                conversation=store,
                schedule_service=get_schedule_service(),
                application_service=business_services.applications,
            )
    except ValueError as exc:
        st.warning(str(exc))
        st.stop()

    if settings.vectors_enabled:
        mode_caption = "已启用知识库和长期偏好"
    else:
        mode_caption = "基础对话模式（岗位搜索与匹配工具可用）"
    st.caption(mode_caption)

    _render_tool_sidebar(st.session_state.agent, current)
    # 授权框渲染之后再同步，保证本轮使用的就是用户刚勾选的值。
    _sync_tool_context(st.session_state.agent, current)

    question = st.chat_input("输入问题")
    if question:
        try:
            with st.spinner("处理中"):
                st.session_state.agent.ask(question, current)
        except Exception as exc:
            st.error(f"本轮未完成（{type(exc).__name__}），请检查服务配置和存储。")
        else:
            # ask 已保存完整问答，重跑后从 JSONL 读取并展示新历史。
            st.rerun()


def build_app_pages():
    """应用导航页清单：保留原有页面并接入 B4 邮件/日程、A4 材料/投递页面。"""
    return [
        st.Page(chat_page, title="对话", icon=":material/chat:", default=True),
        st.Page(render_job_search_page, title="岗位搜索", icon=":material/search:"),
        st.Page(render_job_import_page, title="导入岗位", icon=":material/edit_note:"),
        st.Page(render_resume_page, title="简历管理", icon=":material/description:"),
        st.Page(render_materials_page, title="求职材料", icon=":material/article:"),
        st.Page(render_application_page, title="投递记录", icon=":material/send:"),
        st.Page(render_review_page, title="求职复盘", icon=":material/insights:"),
        st.Page(render_mail_page, title="邮件", icon=":material/mail:"),
        st.Page(render_schedule_page, title="日程", icon=":material/calendar_month:"),
        planning_page(),
    ]


if __name__ == "__main__":
    st.set_page_config(page_title="职序 · CareerFlow", page_icon=":material/work:", layout="wide")
    # 应用顶层先初始化/取得当前浏览器会话唯一共享的日程仓储；后续页面切换、
    # 聊天切换与 Streamlit 普通重跑都复用同一实例，ReactAgent 与页面共享它。
    get_schedule_repository()
    st.navigation(build_app_pages()).run()
