"""已确认材料快照的内容指纹。

指纹是 ``ConfirmedMaterial`` 全部字段的规范化 JSON（键排序、UTF-8）的 SHA-256。
审批任务保存创建时的指纹，恢复/执行前重新计算并比对；因此仅修改材料版本数字、
替换材料 ID 或仅切换同版本的其它材料都不能复用到旧审批。
"""
from __future__ import annotations

import hashlib
import json

from career.materials.models import ConfirmedMaterial


def confirmed_material_fingerprint(confirmed: ConfirmedMaterial) -> str:
    if not isinstance(confirmed, ConfirmedMaterial):
        raise TypeError("confirmed 必须是 ConfirmedMaterial")
    payload = confirmed.model_dump(mode="json")
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = ["confirmed_material_fingerprint"]
