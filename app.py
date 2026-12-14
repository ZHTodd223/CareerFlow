"""本机单用户调试页。会话选择只决定加载哪段历史。"""
from uuid import uuid4

import streamlit as st

from agent.react_agent import ReactAgent
from config import settings
from memory.conversation import Conversation

st.title("职序 · CareerFlow")
store = Conversation()
sessions = store.sessions("local")
if "current" not in st.session_state:
    st.session_state.current = next(reversed(sessions), "default")
if st.sidebar.button("新建对话"):
    st.session_state.current = uuid4().hex
for sid, turns in reversed(list(sessions.items())):
    if st.sidebar.button(turns[0]["question"][:20], key=sid):
        st.session_state.current = sid
current = st.session_state.current
for turn in sessions.get(current, []):
    st.chat_message("user").write(turn["question"])
    st.chat_message("assistant").write(turn["answer"])

try:
    if "agent" not in st.session_state:
        st.session_state.agent = ReactAgent(conversation=store)
except ValueError as exc:
    st.warning(str(exc))
    st.stop()

st.caption("已启用知识库和长期偏好" if settings.vectors_enabled else "基础对话模式")
if question := st.chat_input("输入问题"):
    try:
        with st.spinner("处理中"):
            st.session_state.agent.ask(question, current)
    except Exception as exc:
        st.error(f"本轮未完成（{type(exc).__name__}），请检查服务配置和存储。")
    else:
        st.rerun()
