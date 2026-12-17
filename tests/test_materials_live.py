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


@unittest.skipUnless(LIVE, "需要真实模型；设置 RUN_MATERIAL_LIVE_TESTS=1 后运行")
class MaterialLiveTests(unittest.TestCase):
    def test_cover_letter_real_model_closed_loop(self):
        """合成简历 + 合成岗位 → 生成求职信 → 校验 → 确认。"""
        service = MaterialService()
        record = service.generate(
            make_resume(),
            make_job(),
            MaterialType.COVER_LETTER,
            consented=True,
        )
        self.assertIsNotNone(record.draft)
        self.assertIsNotNone(record.draft.content.strip())
        self.assertTrue(record.draft.facts)
        for fact in record.draft.facts:
            if fact.is_placeholder:
                continue
            self.assertTrue(fact.evidence or fact.user_supplied)
        if not record.draft.unsupported_claims:
            confirmed = service.confirm(record, acknowledged=True)
            self.assertIsNotNone(confirmed.confirmed)
            self.assertEqual(confirmed.confirmed.job_identity, make_job().identity)


if __name__ == "__main__":
    unittest.main()
