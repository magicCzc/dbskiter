"""
MCP 工具注册框架

文件功能：提供 MCP 工具的定义、注册、校验与执行框架，
         以及数据库连接器的复用辅助函数。
主要类：
    - ToolRegistry: MCP 工具注册表（注册/发现/执行）
    - Tool: 单个 MCP 工具定义
    - ToolParameter: 工具参数定义
    - ParameterType: 参数类型枚举

作者：MagiCzc
创建时间：2026-12-04
最后修改：2026-12-04
"""

import logging
import os
from typing import Dict, Any, List, Optional, Callable, Awaitable
from dataclasses import dataclass, field
from enum import Enum

from dbskiter.shared.unified_connector import UnifiedConnector
from dbskiter.cli.config import Config

logger = logging.getLogger(__name__)

# 连接器缓存：同一数据库标识复用同一连接，
# 避免每次工具调用重新建连（Oracle JDBC 建连代价尤其高）
_connector_cache: Dict[str, UnifiedConnector] = {}


def get_connector_for_database(database: str) -> UnifiedConnector:
    """
    功能描述：根据数据库标识获取（或复用缓存的）UnifiedConnector。

    参数说明：
    - database: [str] 数据库别名，映射到环境变量前缀 DB_{ALIAS}_*
      [示例值] "prod" → 读取 DB_PROD_HOST / DB_PROD_USER 等

    返回说明：
    - [UnifiedConnector] 配置好的连接器实例（来自缓存或新建）

    使用示例：
    >>> connector = get_connector_for_database("prod")

    异常情况：
    - 环境变量缺失：Config.from_env 内部给出默认值或抛出配置错误，
      由上层 ToolRegistry.execute 统一捕获并返回错误响应
    """
    # 命中缓存直接返回，避免重复建连
    if database in _connector_cache:
        return _connector_cache[database]

    prefix = f"DB_{database.upper()}"

    # Oracle JDBC 驱动路径不属于标准 Config 字段，通过 extra 透传
    jdbc_driver = os.getenv(f"{prefix}_JDBC_DRIVER")

    config = Config.from_env(prefix=prefix)
    if jdbc_driver:
        config.extra["jdbc_driver_path"] = jdbc_driver

    connector = UnifiedConnector(
        dialect=config.dialect,
        host=config.host,
        port=config.port,
        username=config.username,
        password=config.password,
        database=config.database,
        **config.extra,
    )

    _connector_cache[database] = connector
    return connector


def close_all_connectors() -> None:
    """
    功能描述：关闭并清空所有缓存的数据库连接器，用于服务退出时释放资源。

    参数说明：无

    返回说明：
    - [None] 无返回值

    使用示例：
    >>> close_all_connectors()

    异常情况：
    - 单个连接关闭失败：记录日志并继续关闭其余连接，不向上抛出
    """
    for name, connector in _connector_cache.items():
        try:
            connector.close()
        except Exception as e:  # noqa: BLE001 - 退出清理阶段逐个兜底
            logger.warning(f"关闭连接器失败: {name}, 错误: {e}")
    _connector_cache.clear()
    logger.info("所有缓存的数据库连接器已关闭")


class ParameterType(Enum):
    """
    MCP 工具参数类型枚举

    对应 JSON Schema 的基本类型，供 Tool.to_dict 转换使用。
    """

    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    ARRAY = "array"
    OBJECT = "object"


@dataclass
class ToolParameter:
    """
    功能描述：MCP 工具的单个参数定义。

    属性说明：
    - name: [str] 参数名 [示例值] "sql"
    - type: [ParameterType] 参数类型 [示例值] ParameterType.STRING
    - description: [str] 参数描述（对 AI 客户端可见）
    - required: [bool] 是否必填 [示例值] True
    - default: [Any] 缺省值 [示例值] 10
    - enum: [Optional[List[Any]]] 可选值列表 [示例值] ["csv", "json"]
    """

    name: str
    type: ParameterType
    description: str
    required: bool = False
    default: Any = None
    enum: Optional[List[Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        """
        功能描述：转换为 JSON Schema 属性字典。

        参数说明：无

        返回说明：
        - [Dict[str, Any]] 包含 type/description，及可选的
          required/default/enum 字段

        使用示例：
        >>> ToolParameter("limit", ParameterType.INTEGER, "最大行数",
        ...               default=10).to_dict()

        异常情况：无（纯数据转换）
        """
        result: Dict[str, Any] = {
            "type": self.type.value,
            "description": self.description,
        }
        if self.required:
            result["required"] = True
        if self.default is not None:
            result["default"] = self.default
        if self.enum:
            result["enum"] = self.enum
        return result


@dataclass
class Tool:
    """
    功能描述：单个 MCP 工具的定义（名称、描述、参数、处理器）。

    属性说明：
    - name: [str] 工具唯一名 [示例值] "sql_execute"
    - description: [str] 工具描述（对 AI 客户端可见）
    - parameters: [List[ToolParameter]] 参数列表
    - handler: [Optional[Callable]] 异步处理器，接收参数字典，
      返回结果字典 [示例值] handle_sql_execute
    """

    name: str
    description: str
    parameters: List[ToolParameter] = field(default_factory=list)
    handler: Optional[Callable[[Dict[str, Any]], Awaitable[Dict[str, Any]]]] = None

    def validate_params(self, params: Dict[str, Any]) -> tuple:
        """
        功能描述：校验调用参数是否符合工具定义（必填项 + 类型 + 枚举）。

        参数说明：
        - params: [Dict[str, Any]] 调用方传入的参数字典

        返回说明：
        - [tuple] (is_valid, error_message)，校验通过时 error_message 为 None

        使用示例：
        >>> tool.validate_params({"sql": "SELECT 1"})
        (True, None)

        异常情况：无（返回错误信息而非抛出异常）
        """
        for param in self.parameters:
            # 必填参数缺失直接失败
            if param.required and param.name not in params:
                return False, f"缺少必填参数: {param.name}"

            if param.name in params:
                value = params[param.name]

                # 类型校验：按参数类型逐一比对 Python 类型
                if param.type == ParameterType.STRING and not isinstance(value, str):
                    return False, f"参数 '{param.name}' 必须是字符串"
                if param.type == ParameterType.INTEGER and not isinstance(value, int):
                    return False, f"参数 '{param.name}' 必须是整数"
                if param.type == ParameterType.NUMBER and not isinstance(
                    value, (int, float)
                ):
                    return False, f"参数 '{param.name}' 必须是数字"
                if param.type == ParameterType.BOOLEAN and not isinstance(value, bool):
                    return False, f"参数 '{param.name}' 必须是布尔值"

                # 枚举校验：值必须在允许范围内
                if param.enum and value not in param.enum:
                    return False, f"参数 '{param.name}' 必须是 {param.enum} 之一"

        return True, None


class ToolRegistry:
    """
    功能描述：MCP 工具注册表，提供工具的注册、发现与统一执行入口。

    使用示例：
        >>> registry = ToolRegistry()
        >>> registry.register_tool(tool, category="sql")
        >>> result = await registry.execute("sql_execute", {"sql": "SELECT 1"})

    异常情况：
    - 注册重名工具：抛出 ValueError
    - 执行阶段异常：处理器内部异常被捕获并转换为错误响应字典
    """

    def __init__(self):
        """初始化注册表（空工具表 + 空分类索引）。"""
        self._tools: Dict[str, Tool] = {}
        self._categories: Dict[str, List[str]] = {}
        logger.info("ToolRegistry 初始化完成")

    def register_tool(self, tool: Tool, category: str = "general") -> None:
        """
        功能描述：注册一个工具到指定分类。

        参数说明：
        - tool: [Tool] 工具定义
        - category: [str] 分类名 [示例值] "sql"

        返回说明：
        - [None] 无返回值

        使用示例：
        >>> registry.register_tool(tool, category="diagnose")

        异常情况：
        - 工具重名：抛出 ValueError
        """
        if tool.name in self._tools:
            raise ValueError(f"工具 '{tool.name}' 已存在，不能重复注册")

        self._tools[tool.name] = tool

        if category not in self._categories:
            self._categories[category] = []
        self._categories[category].append(tool.name)
        logger.debug(f"注册工具: {tool.name} (分类: {category})")

    def get_tool(self, name: str) -> Optional[Tool]:
        """
        功能描述：按名称获取工具定义。

        参数说明：
        - name: [str] 工具名

        返回说明：
        - [Optional[Tool]] 工具定义，不存在时返回 None

        使用示例：
        >>> registry.get_tool("sql_execute")

        异常情况：无
        """
        return self._tools.get(name)

    def list_tools(self, category: Optional[str] = None) -> List[Tool]:
        """
        功能描述：列出全部或指定分类下的工具。

        参数说明：
        - category: [Optional[str]] 分类过滤，None 表示全部

        返回说明：
        - [List[Tool]] 工具定义列表

        使用示例：
        >>> registry.list_tools(category="sql")

        异常情况：无
        """
        if category:
            tool_names = self._categories.get(category, [])
            return [self._tools[name] for name in tool_names if name in self._tools]
        return list(self._tools.values())

    async def execute(self, name: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        功能描述：统一执行入口——查找工具、校验参数、调用处理器。

        参数说明：
        - name: [str] 工具名
        - params: [Dict[str, Any]] 调用参数

        返回说明：
        - [Dict[str, Any]] 统一响应结构：
          成功 {"success": True, "data": {...}}
          失败 {"success": False, "error": "..."}

        使用示例：
        >>> result = await registry.execute("monitor_health", {"database": "prod"})

        异常情况：
        - 工具不存在 / 参数不合法 / 处理器异常：均转换为
          {"success": False, "error": ...} 返回，不向协议层抛出
        """
        tool = self.get_tool(name)
        if not tool:
            return {"success": False, "error": f"工具 '{name}' 不存在"}

        # 参数校验失败直接返回，不进入处理器
        valid, error = tool.validate_params(params)
        if not valid:
            return {"success": False, "error": error}

        if not tool.handler:
            return {"success": False, "error": f"工具 '{name}' 未配置处理器"}

        try:
            result = await tool.handler(params)
            return {"success": True, "data": result}
        except Exception as e:
            # 处理器异常统一兜底，保证 MCP 协议层始终收到结构化响应
            logger.exception(f"工具执行失败: {name}")
            return {"success": False, "error": f"执行失败: {str(e)}"}


def create_database_param(required: bool = True) -> ToolParameter:
    """
    功能描述：创建标准的 database 参数定义（数据库别名）。

    参数说明：
    - required: [bool] 是否必填 [示例值] True

    返回说明：
    - [ToolParameter] database 参数定义

    使用示例：
    >>> param = create_database_param()

    异常情况：无
    """
    return ToolParameter(
        name="database",
        type=ParameterType.STRING,
        description="数据库连接别名（对应 .env 中 DB_{别名}_* 配置组）",
        required=required,
    )
