"""设置中心的受控业务异常；消息可直接返回前端，不携带路径、密钥或堆栈。"""
from __future__ import annotations


class SettingsError(Exception):
    """设置业务错误基类。"""

    status_code = 400
    code = "settings_error"


class SettingsValidationError(SettingsError):
    status_code = 422
    code = "settings_invalid"


class SettingsRevisionConflict(SettingsError):
    status_code = 409
    code = "settings_revision_conflict"


class SettingsSecretTargetConfirmationRequired(SettingsError):
    status_code = 409
    code = "settings_secret_target_confirmation_required"


class SettingsStoreError(SettingsError):
    status_code = 500
    code = "settings_store_unavailable"


class SettingsConnectionRejected(SettingsError):
    status_code = 400
    code = "settings_candidate_invalid"


__all__ = [
    "SettingsError",
    "SettingsValidationError",
    "SettingsRevisionConflict",
    "SettingsSecretTargetConfirmationRequired",
    "SettingsStoreError",
    "SettingsConnectionRejected",
]