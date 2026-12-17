"""A1 真实模型验收：使用合成简历与合成岗位，默认跳过。

运行方式：
    RUN_MATERIAL_LIVE_TESTS=1 uv run python -m unittest tests.test_materials_live -v

需要 .env 中已配置 CHAT_API_KEY / CHAT_BASE_URL / CHAT_MODEL_NAME。
"""
from __future__ import annotations

import os
import unittest

from career.materials import MaterialService, MaterialType
from tests.test_materials import make_job, make_resume

LIVE = os.environ.get("RUN_MATERIAL_LIVE_TESTS") == "1"


def run_closed_loop(service: MaterialService) -> None:
    """执行“生成 → 事实校验 → 确认”闭环；校验不通过时显式失败，而不是跳过确认。"""
    record = service.generate(
        make_resume(),
        make_job(),
        MaterialType.COVER_LETTER,
        consented=True,
    )
    if record.draft is None:
        raise AssertionError("真实模型未返回材料草稿，闭环未完成。")
    if not record.draft.content.strip():
        raise AssertionError("真实模型返回空正文，闭环未完成。")
    if not record.draft.facts:
        raise AssertionError("真实模型未返回任何事实断言，闭环未完成。")
    for fact in record.draft.facts:
        if not fact.is_placeholder and not (fact.evidence or fact.user_supplied):
            raise AssertionError("事实断言缺少证据或用户补充标记：" + fact.statement)

    if record.draft.unsupported_claims:
        statements = "；".join(item.statement for item in record.draft.unsupported_claims)
        raise AssertionError(
            "真实模型输出未能通过事实校验，闭环未完成。"
            "以下断言缺少简历依据，需修正提示词/模型后再运行：" + statements
        )

    confirmed = service.confirm(record, acknowledged=True)
    if confirmed.confirmed is None:
        raise AssertionError("确认未生成快照，闭环未完成。")
    if confirmed.confirmed.job_identity != make_job().identity:
        raise AssertionError("确认快照的岗位标识与生成岗位不一致。")
    if confirmed.confirmed.resume_confirmed_at != make_resume().confirmed_at:
        raise AssertionError("确认快照的简历确认时间与生成时不一致。")


@unittest.skipUnless(LIVE, "需要真实模型；设置 RUN_MATERIAL_LIVE_TESTS=1 后运行")
class MaterialLiveTests(unittest.TestCase):
    def test_cover_letter_real_model_closed_loop(self):
        """合成简历 + 合成岗位 → 生成求职信 → 校验 → 确认。"""
        run_closed_loop(MaterialService())


if __name__ == "__main__":
    unittest.main()
