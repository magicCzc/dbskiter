"""
MCP Server 包初始化

文件功能：导出 dbskiter.mcp_server 包的公共接口。
         自 v2.0 起由独立仓库 dbskiter-mcp-server 收编而来，
         原独立仓库不再维护。

IMPORTANT: 本文件顶层禁止直接导入 server 模块——server 依赖
第三方 mcp 库（仅 [mcp] extra 提供），若顶层导入会导致只装
核心依赖的环境（如 CI 测试 job）在 import dbskiter.mcp_server.*
时即崩溃。server 通过 PEP 562 __getattr__ 惰性加载。

作者：MagiCzc
创建时间：2026-12-04
最后修改：2026-12-04
"""

from typing import Any

from dbskiter.mcp_server.registry import ToolRegistry
from dbskiter.mcp_server.tools import create_tool_registry

__all__ = [
    "DBSKiterMCPServer",
    "main",
    "create_tool_registry",
    "ToolRegistry",
]

# 惰性加载映射：仅当访问这些属性时才导入 server 模块（及其 mcp 依赖）
_LAZY_IMPORTS = {
    "DBSKiterMCPServer": "dbskiter.mcp_server.server",
    "main": "dbskiter.mcp_server.server",
}


def __getattr__(name: str) -> Any:
    """
    功能描述：PEP 562 包级惰性导入——DBSKiterMCPServer/main 首次访问时
             才加载 server 模块。

    参数说明：
    - name: [str] 被访问的属性名

    返回说明：
    - [Any] 惰性加载的目标对象

    使用示例：
    >>> from dbskiter.mcp_server import DBSKiterMCPServer  # 触发惰性加载

    异常情况：
    - 属性名不在惰性表内：抛出 AttributeError（标准行为）
    """
    if name in _LAZY_IMPORTS:
        import importlib

        module = importlib.import_module(_LAZY_IMPORTS[name])
        return getattr(module, name)
    raise AttributeError(f"module 'dbskiter.mcp_server' has no attribute '{name}'")
