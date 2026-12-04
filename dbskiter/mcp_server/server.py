"""
DBSKiter MCP Server

文件功能：DBSKiter 的 MCP（Model Context Protocol）stdio 服务入口。
         自 v2.0 起从独立仓库 dbskiter-mcp-server 收编进主包，
         消除跨仓依赖漂移；SQL 执行统一接入 MCPSecurityWrapper 安全链。
主要类：
    - DBSKiterMCPServer: MCP Server 封装（list_tools / call_tool 处理）

使用方式：
    # 命令行启动
    $ dbskiter-mcp
    # 或模块方式
    $ python -m dbskiter.mcp_server

作者：MagiCzc
创建时间：2026-12-04
最后修改：2026-12-04
"""

import asyncio
import json
import logging
import sys
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

import dbskiter
from dbskiter.mcp_server.registry import ToolRegistry, close_all_connectors
from dbskiter.mcp_server.tools import create_tool_registry

# 配置日志输出到 stderr：MCP stdio 协议中 stdout 被协议占用，
# 日志必须走 stderr 才不会污染协议流（IMPORTANT）
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def app_lifespan(server: Server) -> AsyncIterator[ToolRegistry]:
    """
    功能描述：应用生命周期管理——启动时构建工具注册表，退出时释放连接。

    参数说明：
    - server: [Server] MCP Server 实例（未直接使用，签名约定）

    返回说明：
    - [AsyncIterator[ToolRegistry]] yield 已初始化的注册表

    使用示例：
    >>> async with app_lifespan(server) as registry:
    ...     ...

    异常情况：退出阶段 close_all_connectors 内部逐个兜底，不抛出
    """
    logger.info("DBSKiter MCP Server 启动中")
    registry = create_tool_registry()
    logger.info(f"已加载 {len(registry.list_tools())} 个工具")
    try:
        yield registry
    finally:
        # 退出时统一释放缓存的数据库连接
        close_all_connectors()
        logger.info("DBSKiter MCP Server 已关闭")


class DBSKiterMCPServer:
    """
    功能描述：DBSKiter MCP Server，通过 stdio 与 AI 客户端通信，
             将数据库诊断/监控/安全/SQL 能力以 MCP 工具形式暴露。

    属性说明：
    - server: [Server] 底层 MCP 协议 Server 实例

    使用示例：
        >>> server = DBSKiterMCPServer()
        >>> server.run()

    异常情况：
    - 协议层异常：run() 中统一记录日志并以非零码退出
    """

    def __init__(self, name: str = "dbskiter"):
        """
        功能描述：初始化 MCP Server 并注册协议处理器。

        参数说明：
        - name: [str] Server 标识名 [示例值] "dbskiter"

        返回说明：无

        使用示例：
        >>> server = DBSKiterMCPServer()

        异常情况：mcp 库导入失败时在模块导入阶段即报错，属部署问题
        """
        self.server = Server(name, version=dbskiter.__version__, lifespan=app_lifespan)
        self._setup_handlers()
        logger.info(f"DBSKiterMCPServer 初始化完成 (name: {name})")

    def _setup_handlers(self) -> None:
        """
        功能描述：注册 MCP 协议处理器（list_tools / call_tool）。

        参数说明：无

        返回说明：
        - [None] 无返回值

        使用示例：
        >>> server._setup_handlers()  # 由 __init__ 内部调用

        异常情况：注册表上下文缺失时 request_context 取值会抛异常，
                 属协议层使用错误
        """

        @self.server.list_tools()
        async def list_tools() -> list:
            """
            功能描述：响应客户端的 tools/list 请求，返回工具定义。

            参数说明：无

            返回说明：
            - [list] MCP Tool 定义列表（含 inputSchema）

            异常情况：lifespan 上下文未就绪时抛出，由协议层处理
            """
            registry: ToolRegistry = self.server.request_context.lifespan_context
            tools = registry.list_tools()
            converted = []
            for t in tools:
                # NOTE: 属性级不允许布尔 required（JSON Schema 规范中 required
                # 只能是对象顶层的字符串数组），必须从属性字典中剥离，
                # 否则 mcp SDK 的元校验会拒绝整个 inputSchema
                properties = {}
                for p in t.parameters:
                    prop = p.to_dict()
                    prop.pop("required", None)
                    properties[p.name] = prop
                converted.append(
                    Tool(
                        name=t.name,
                        description=t.description,
                        inputSchema={
                            "type": "object",
                            "properties": properties,
                            "required": [p.name for p in t.parameters if p.required],
                        },
                    )
                )
            return converted

        @self.server.call_tool()
        async def call_tool(name: str, arguments: dict) -> list:
            """
            功能描述：响应工具调用请求——查注册表执行并格式化结果。

            参数说明：
            - name: [str] 工具名
            - arguments: [dict] 调用参数

            返回说明：
            - [list] TextContent 列表（JSON 文本或错误信息）

            异常情况：注册表执行已兜底所有异常，此处不会向上抛出
            """
            registry: ToolRegistry = self.server.request_context.lifespan_context
            logger.info(f"执行工具: {name}")

            result = await registry.execute(name, arguments or {})

            if result.get("success"):
                # 成功结果序列化为 JSON 文本（非 ASCII 保留原字符）
                content = json.dumps(
                    result.get("data", {}),
                    indent=2,
                    ensure_ascii=False,
                    default=str,
                )
                return [TextContent(type="text", text=content)]

            error_msg = result.get("error", "未知错误")
            return [TextContent(type="text", text=f"Error: {error_msg}")]

    async def run_async(self) -> None:
        """
        功能描述：异步运行 Server，通过 stdio 监听客户端连接。

        参数说明：无

        返回说明：
        - [None] 阻塞至连接结束

        使用示例：
        >>> asyncio.run(server.run_async())

        异常情况：stdio 流异常由 mcp 库抛出，run() 中统一捕获
        """
        logger.info("DBSKiter MCP Server 开始监听 stdio")
        async with stdio_server() as (read_stream, write_stream):
            await self.server.run(
                read_stream,
                write_stream,
                self.server.create_initialization_options(),
            )

    def run(self) -> None:
        """
        功能描述：阻塞式运行入口（处理 Ctrl+C 优雅退出）。

        参数说明：无

        返回说明：
        - [None] 无返回值

        使用示例：
        >>> DBSKiterMCPServer().run()

        异常情况：
        - KeyboardInterrupt：正常退出（exit 0）
        - 其他异常：记录日志后以退出码 1 结束
        """
        try:
            asyncio.run(self.run_async())
        except KeyboardInterrupt:
            logger.info("服务已由用户停止")
        except Exception as e:
            logger.exception(f"Server 错误: {e}")
            sys.exit(1)


def main() -> None:
    """
    功能描述：命令行入口函数（dbskiter-mcp / python -m dbskiter.mcp_server）。

    参数说明：无

    返回说明：
    - [None] 阻塞运行直至退出

    使用示例：
    >>> main()

    异常情况：由 DBSKiterMCPServer.run 内部统一处理
    """
    DBSKiterMCPServer().run()


if __name__ == "__main__":
    main()
