"""求职材料生成模块对外导出：只导出契约中的名字。"""
from career.materials.models import (
    ConfirmedMaterial,
    MaterialConfirmationRequired,
    MaterialConsentRequired,
    MaterialDraft,
    MaterialError,
    MaterialFact,
    MaterialGenerationError,
    MaterialInputError,
    MaterialRecord,
    MaterialType,
    MaterialUnresolvedClaims,
    MaterialValidationError,
)
from career.materials.service import MaterialService

__all__ = [
    "ConfirmedMaterial",
    "MaterialConfirmationRequired",
    "MaterialConsentRequired",
    "MaterialDraft",
    "MaterialError",
    "MaterialFact",
    "MaterialGenerationError",
    "MaterialInputError",
    "MaterialRecord",
    "MaterialService",
    "MaterialType",
    "MaterialUnresolvedClaims",
    "MaterialValidationError",
]
