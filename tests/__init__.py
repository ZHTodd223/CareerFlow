"""测试包入口：在导入任何项目模块前隔离测试环境配置与运行数据路径。"""
from tests import _test_env  # noqa: F401
