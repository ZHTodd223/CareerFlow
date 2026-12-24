"""兼容原有服务导入路径。"""
from career.applications.service import ApplicationService
from career.materials.records import MaterialRecordService

__all__ = ["ApplicationService", "MaterialRecordService"]
