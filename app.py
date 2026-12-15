"""本机单用户调试页。会话选择只决定加载哪段历史。"""
from uuid import uuid4

import streamlit as st

from agent.react_agent import ReactAgent
from config import settings
from memory.conversation import Conversation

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
    mode_caption = "基础对话模式"
st.caption(mode_caption)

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
