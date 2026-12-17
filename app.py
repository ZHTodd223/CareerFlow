"""本机单用户页面：保留聊天，并增加独立的简历管理入口。"""
from uuid import uuid4

import streamlit as st

from agent.react_agent import ReactAgent
from career.job_import_page import render_job_import_page
from career.job_search_page import render_job_search_page
from career.resume_page import render_resume_page
from config import settings
from memory.conversation import Conversation


def _sync_tool_context(agent: ReactAgent, session: str) -> None:
    """把应用层可信状态同步到当前对话的工具上下文。

    两件事只由这里做，工具与模型都无法代劳：

    1. **已确认画像**：从简历页面的会话状态读取 ``record.confirmed``。
       工具不接受模型提供的 ``ConfirmedResume``，只认这里写入的那一份。
    2. **外发授权**：用户在侧边栏勾选后才为 True，取消勾选立即失效。

    这段代码每次脚本重跑都会执行，因此取消确认简历后工具会立刻看不到画像。
    """
    state = agent.session_state(session)
    record = st.session_state.get("resume_record")
    state.confirmed_resume = getattr(record, "confirmed", None)
    state.consent_for_external_model = (
        st.session_state.get("chat_external_model_consent") is True
    )


def _render_tool_sidebar(agent: ReactAgent, session: str) -> None:
    """最小授权交互：只加一个勾选框，不新建页面。"""
    with st.sidebar:
        st.divider()
        st.caption("求职工具授权")
        state = agent.session_state(session)
        if state.confirmed_resume is None:
            st.caption("当前对话没有已确认画像。请先在“简历管理”完成确认，匹配与解释工具才能使用。")
        else:
            st.caption("已读取当前对话确认的画像。")
        st.checkbox(
            "允许把画像与岗位内容发送给外部模型做 AI 匹配解释",
            key="chat_external_model_consent",
            help="勾选后 explain_job_match 才会调用模型；不勾选时该工具返回 denied，不发起请求。",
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
            # 只在当前浏览器会话首次使用时创建模型和工具。
            st.session_state.agent = ReactAgent(conversation=store)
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


st.set_page_config(page_title="职序 · CareerFlow", page_icon=":material/work:", layout="wide")
pages = [
    st.Page(chat_page, title="对话", icon=":material/chat:", default=True),
    st.Page(render_job_search_page, title="岗位搜索", icon=":material/search:"),
    st.Page(render_job_import_page, title="导入岗位", icon=":material/edit_note:"),
    st.Page(render_resume_page, title="简历管理", icon=":material/description:"),
]
st.navigation(pages).run()
