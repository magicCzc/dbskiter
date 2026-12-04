"""
MCP 工具集（收敛版）

文件功能：定义并注册对外暴露的 MCP 工具。v2.0 起工具面从 40+ 收敛到 11 个
         高频组合工具，所有 SQL 执行统一走 MCPSecurityWrapper 安全链
         （只读强制 → 注入检测 → 风险评估 → 审计日志）。
主要函数：
    - create_tool_registry: 创建并注册全部工具的注册表
    - handle_sql_execute: SQL 安全执行（唯一写路径受控入口）

安全设计（IMPORTANT）：
    1. 不暴露任何数据导入工具（sql_import 已移除，导入属于写操作，
       不应通过 AI 助手触发）
    2. sql_export 的输出路径强制白名单：仅允许写入 DBSKITER_EXPORT_DIR
       （默认 ./exports）目录内
    3. sql_execute 默认只读，写操作被 ReadOnlyEnforcer 拦截，
       CRITICAL 级操作必须显式传 force=True

作者：MagiCzc
创建时间：2026-12-04
最后修改：2026-12-04
"""

import logging
import os
from pathlib import Path
from typing import Dict, Any, Optional

from dbskiter.mcp_server.registry import (
    ToolRegistry,
    Tool,
    ToolParameter,
    ParameterType,
    create_database_param,
    get_connector_for_database,
)
from dbskiter.shared.unified_connector import UnifiedConnector
from dbskiter.mcp_integration import MCPSecurityWrapper
from dbskiter.db_diagnose.skill import DiagnoseSkill
from dbskiter.db_monitor.skill import MonitorSkill
from dbskiter.db_security.skill import SecuritySkill
from dbskiter.db_lock_analyzer.skill import LockAnalyzerSkill

logger = logging.getLogger(__name__)

# 导出文件允许的扩展名白名单
_EXPORT_FORMATS = ("csv", "json", "sql")


def _get_export_root() -> Path:
    """
    功能描述：获取导出文件白名单根目录（环境变量或默认 ./exports）。

    参数说明：无

    返回说明：
    - [Path] 解析为绝对路径的白名单根目录

    使用示例：
    >>> root = _get_export_root()

    异常情况：无（目录不存在时在写入阶段由 DataExporter 创建）
    """
    root = os.getenv("DBSKITER_EXPORT_DIR") or os.path.join(os.getcwd(), "exports")
    return Path(root).resolve()


def _resolve_export_path(output_path: str) -> tuple:
    """
    功能描述：将用户传入的导出路径约束到白名单目录内（防目录穿越）。

    参数说明：
    - output_path: [str] 调用方传入的输出路径，相对路径基于白名单根目录解析
      [示例值] "orders.csv" / "sub/data.json"

    返回说明：
    - [tuple] (is_allowed, resolved_path_str, error_message)
      校验通过时 error_message 为 None

    使用示例：
    >>> _resolve_export_path("orders.csv")
    (True, 'E:\\work\\exports\\orders.csv', None)

    异常情况：无（返回错误信息而非抛出异常）
    """
    root = _get_export_root()

    # 相对路径基于白名单根目录解析；绝对路径先 resolve 再做归属校验
    candidate = Path(output_path)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        candidate = candidate.resolve()
    except OSError as e:
        return False, "", f"路径解析失败: {e}"

    # 核心防线：resolve 后的路径必须仍位于白名单目录内，
    # 拦截 "../" 穿越与符号链接逃逸
    try:
        candidate.relative_to(root)
    except ValueError:
        return False, "", (
            f"output_path 必须位于导出白名单目录内: {root} "
            f"（可通过 DBSKITER_EXPORT_DIR 环境变量调整）"
        )

    # 扩展名白名单：仅允许与导出格式匹配的文件类型
    if candidate.suffix.lower().lstrip(".") not in _EXPORT_FORMATS:
        return False, "", f"导出文件扩展名必须是 {_EXPORT_FORMATS} 之一"

    return True, str(candidate), None


def _create_security_wrapper(connector: UnifiedConnector) -> MCPSecurityWrapper:
    """
    功能描述：为指定连接器创建 MCP 安全包装器（统一 SQL 执行安全链入口）。

    参数说明：
    - connector: [UnifiedConnector] 数据库连接器

    返回说明：
    - [MCPSecurityWrapper] 已启用审计的安全包装器

    使用示例：
    >>> wrapper = _create_security_wrapper(connector)

    异常情况：无（初始化失败会在处理器执行时被 ToolRegistry 捕获）
    """
    return MCPSecurityWrapper(connector=connector, enable_audit=True)


# ============================================================================
# SQL 工具（安全链统一入口）
# ============================================================================


async def handle_sql_execute(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：通过 MCPSecurityWrapper 安全链执行 SQL。
             只读模式下写操作被拦截；CRITICAL 级操作必须显式 force=True；
             所有执行记录审计日志。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）
      - sql: [str] SQL 语句（必填）
      - force: [bool] 是否强制执行 CRITICAL 级操作（默认 False）
      - confirmed: [bool] 是否已二次确认（默认 False）

    返回说明：
    - [Dict[str, Any]] MCPSecurityWrapper.execute_sql 的统一响应
      （成功数据 / requires_confirmation / blocked 结构）

    使用示例：
    >>> await handle_sql_execute({"database": "prod", "sql": "SELECT 1"})

    异常情况：
    - SQL 为空 / 注入特征 / 只读拦截：返回结构化拒绝响应，不抛异常
    """
    database = params["database"]
    sql = params["sql"]
    force = params.get("force", False)
    confirmed = params.get("confirmed", False)

    connector = get_connector_for_database(database)
    # IMPORTANT: 所有 SQL 统一走安全链，禁止绕过直连执行器
    with _create_security_wrapper(connector) as wrapper:
        return wrapper.execute_sql(
            sql=sql,
            database=database,
            force=force,
            confirmed=confirmed,
        )


async def handle_sql_validate(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：仅校验 SQL 的风险等级与影响范围，不执行。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）
      - sql: [str] SQL 语句（必填）

    返回说明：
    - [Dict[str, Any]] 风险评估结果（sql_type/risk_level/requires_force 等）

    使用示例：
    >>> await handle_sql_validate({"database": "prod", "sql": "DELETE FROM t"})

    异常情况：
    - SQL 解析失败：返回 {"valid": False, "error": ...}
    """
    connector = get_connector_for_database(params["database"])
    with _create_security_wrapper(connector) as wrapper:
        return wrapper.validate_sql(params["sql"], params["database"])


async def handle_sql_export(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：导出表或查询结果到白名单目录（csv/json/sql 格式）。
             路径穿越与任意位置写文件被 _resolve_export_path 拦截。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）
      - output_path: [str] 输出文件路径，限白名单目录内（必填）
      - table: [str] 表名（与 sql 二选一）
      - sql: [str] 查询语句（与 table 二选一）
      - format: [str] 导出格式 csv/json/sql（默认 csv）

    返回说明：
    - [Dict[str, Any]] 导出结果（文件路径 / 行数）或拒绝原因

    使用示例：
    >>> await handle_sql_export({"database": "prod",
    ...     "table": "orders", "output_path": "orders.csv"})

    异常情况：
    - 路径越界 / 扩展名不合法：返回 {"success": False, "error": ...}
    - table 与 sql 均未提供：返回参数错误
    """
    output_path = params["output_path"]

    # 安全前置校验：先定位白名单，再触碰数据库
    allowed, resolved, error = _resolve_export_path(output_path)
    if not allowed:
        return {"success": False, "error": error}

    fmt = params.get("format", "csv")
    table: Optional[str] = params.get("table")
    sql: Optional[str] = params.get("sql")

    # table 与 sql 必须二选一，避免歧义调用
    if not table and not sql:
        return {"success": False, "error": "必须提供 table 或 sql 之一"}

    # IMPORTANT: 导出语义是"取数"，必须无条件要求只读语句。
    # export_query 会直接执行传入 SQL，若不校验，写操作可借
    # 导出通道绕过只读防线——此检查不可移除或降级为可选项。
    # 前置到连接器创建之前：fail-fast，且无需真实数据库即可覆盖测试。
    if sql:
        from dbskiter.sql_master.sql_parser import SQLParser

        try:
            parsed = SQLParser().parse(sql)
        except Exception as e:
            return {"success": False, "error": f"SQL 解析失败: {str(e)}"}
        if not parsed.is_read_only:
            return {
                "success": False,
                "error": "sql_export 仅允许只读语句（SELECT/SHOW/DESC/EXPLAIN），"
                "拒绝执行写操作",
            }

    connector = get_connector_for_database(params["database"])
    from dbskiter.sql_master.skill import SQLMasterSkill

    skill = SQLMasterSkill(connector)
    try:
        if table:
            return skill.export_table(table, resolved, format=fmt)
        return skill.export_query(sql, resolved, format=fmt)
    finally:
        skill.close()


async def handle_sql_schema(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：获取数据库结构信息。提供 table_name 时返回该表的列/索引/
             主键详情；否则返回全部表名清单。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）
      - table_name: [str] 表名（可选）

    返回说明：
    - [Dict[str, Any]] 表清单（["tables"]: [...]）或单表 Schema 详情

    使用示例：
    >>> await handle_sql_schema({"database": "prod", "table_name": "users"})

    异常情况：
    - 表不存在：返回 {"status": "error", "error": ...}
    """
    connector = get_connector_for_database(params["database"])
    from dbskiter.sql_master.skill import SQLMasterSkill

    skill = SQLMasterSkill(connector)
    try:
        table_name: Optional[str] = params.get("table_name")
        if table_name:
            # 单表详情来自 SchemaAwareOptimizer 的缓存式 Schema 探测
            return skill.schema_optimizer.get_table_schema(table_name)
        return {"tables": skill.list_tables()}
    finally:
        skill.close()


# ============================================================================
# 诊断工具
# ============================================================================


async def handle_diagnose_realtime(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：实时诊断数据库当前状态（负载/连接/活跃会话）。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）
      - threshold: [int] 告警阈值 AAS（默认 5）

    返回说明：
    - [Dict[str, Any]] 实时诊断结果（指标 + 结论 + 建议）

    使用示例：
    >>> await handle_diagnose_realtime({"database": "prod", "threshold": 8})

    异常情况：由 ToolRegistry.execute 统一捕获转换为错误响应
    """
    connector = get_connector_for_database(params["database"])
    skill = DiagnoseSkill(connector)
    try:
        return skill.realtime_diagnose(threshold=params.get("threshold", 5))
    finally:
        skill.close()


async def handle_diagnose_slow_queries(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：分析慢查询日志/性能视图，给出 TOP 慢 SQL 与优化建议。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）
      - limit: [int] 返回条数（默认 10）
      - min_time: [float] 最小耗时秒数（默认 1.0）

    返回说明：
    - [Dict[str, Any]] 慢查询分析结果

    使用示例：
    >>> await handle_diagnose_slow_queries({"database": "prod", "limit": 5})

    异常情况：由 ToolRegistry.execute 统一捕获
    """
    connector = get_connector_for_database(params["database"])
    skill = DiagnoseSkill(connector)
    try:
        return skill.analyze_slow_queries(
            limit=params.get("limit", 10),
            min_time=params.get("min_time", 1.0),
        )
    finally:
        skill.close()


async def handle_diagnose_sql(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：对单条 SQL 做深度诊断（执行计划/索引/改写建议）。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）
      - sql: [str] SQL 语句（必填）
      - params: [Dict] SQL 绑定参数（可选）

    返回说明：
    - [Dict[str, Any]] SQL 诊断结果（计划分析 + 优化建议）

    使用示例：
    >>> await handle_diagnose_sql({"database": "prod",
    ...     "sql": "SELECT * FROM orders WHERE id = :id", "params": {"id": 1}})

    异常情况：由 ToolRegistry.execute 统一捕获
    """
    connector = get_connector_for_database(params["database"])
    skill = DiagnoseSkill(connector)
    try:
        return skill.analyze_sql(params["sql"], params.get("params"))
    finally:
        skill.close()


# ============================================================================
# 监控工具
# ============================================================================


async def handle_monitor_health(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：数据库健康检查（评分 + 各维度状态 + 风险项）。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）

    返回说明：
    - [Dict[str, Any]] 健康评估结果（health_status / score / issues）

    使用示例：
    >>> await handle_monitor_health({"database": "prod"})

    异常情况：由 ToolRegistry.execute 统一捕获
    """
    connector = get_connector_for_database(params["database"])
    skill = MonitorSkill(connector)
    try:
        return skill.assess_health()
    finally:
        skill.close()


async def handle_monitor_anomalies(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：异常检测（指标偏离基线/突增突降识别）。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）
      - metric_types: [List[str]] 指标类型列表（可选，缺省全部）

    返回说明：
    - [Dict[str, Any]] 异常检测结果

    使用示例：
    >>> await handle_monitor_anomalies({"database": "prod",
    ...     "metric_types": ["cpu", "connection"]})

    异常情况：由 ToolRegistry.execute 统一捕获
    """
    connector = get_connector_for_database(params["database"])
    skill = MonitorSkill(connector)
    try:
        return skill.detect_anomalies(metric_types=params.get("metric_types"))
    finally:
        skill.close()


# ============================================================================
# 安全与锁工具
# ============================================================================


async def handle_security_audit(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：数据库安全全面审计（配置/权限/弱口令/登录安全等）。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）

    返回说明：
    - [Dict[str, Any]] 完整审计报告

    使用示例：
    >>> await handle_security_audit({"database": "prod"})

    异常情况：由 ToolRegistry.execute 统一捕获
    """
    connector = get_connector_for_database(params["database"])
    skill = SecuritySkill(connector)
    try:
        return skill.full_audit()
    finally:
        skill.close()


async def handle_lock_analyze(params: Dict[str, Any]) -> Dict[str, Any]:
    """
    功能描述：锁分析综合报告（当前锁持有/等待链/死锁历史）。
             用于排查阻塞与死锁问题。

    参数说明：
    - params: [Dict[str, Any]]
      - database: [str] 数据库别名（必填）

    返回说明：
    - [Dict[str, Any]] 锁分析报告（locks / deadlocks / wait_chains）

    使用示例：
    >>> await handle_lock_analyze({"database": "prod"})

    异常情况：由 ToolRegistry.execute 统一捕获
    """
    connector = get_connector_for_database(params["database"])
    skill = LockAnalyzerSkill(connector)
    try:
        return skill.generate_lock_report()
    finally:
        skill.close()


# ============================================================================
# 注册入口
# ============================================================================


def create_tool_registry() -> ToolRegistry:
    """
    功能描述：创建注册表并注册全部 11 个收敛后的 MCP 工具。

    工具清单：
        sql:   sql_execute / sql_validate / sql_export / sql_schema
        诊断:  diagnose_realtime / diagnose_slow_queries / diagnose_sql
        监控:  monitor_health / monitor_anomalies
        安全:  security_audit
        锁:    lock_analyze

    参数说明：无

    返回说明：
    - [ToolRegistry] 已注册全部工具的注册表

    使用示例：
    >>> registry = create_tool_registry()
    >>> len(registry.list_tools())
    11

    异常情况：
    - 工具重名注册：抛出 ValueError（属于编程错误，不应捕获）
    """
    registry = ToolRegistry()

    def _register(tool: Tool, category: str) -> None:
        """内部快捷注册函数，减少重复样板代码。"""
        registry.register_tool(tool, category=category)

    # ---- SQL 工具 ----
    _register(
        Tool(
            name="sql_execute",
            description=(
                "执行 SQL（默认只读模式，写操作被拦截；CRITICAL 级操作需 force=True；"
                "全部执行留审计日志）"
            ),
            parameters=[
                create_database_param(),
                ToolParameter(
                    name="sql", type=ParameterType.STRING,
                    description="SQL 语句", required=True,
                ),
                ToolParameter(
                    name="force", type=ParameterType.BOOLEAN,
                    description="是否强制执行 CRITICAL 级操作", default=False,
                ),
                ToolParameter(
                    name="confirmed", type=ParameterType.BOOLEAN,
                    description="是否已二次确认", default=False,
                ),
            ],
            handler=handle_sql_execute,
        ),
        category="sql",
    )
    _register(
        Tool(
            name="sql_validate",
            description="校验 SQL 风险等级与影响范围（不执行）",
            parameters=[
                create_database_param(),
                ToolParameter(
                    name="sql", type=ParameterType.STRING,
                    description="SQL 语句", required=True,
                ),
            ],
            handler=handle_sql_validate,
        ),
        category="sql",
    )
    _register(
        Tool(
            name="sql_export",
            description=(
                "导出表或查询结果到文件（仅限白名单目录，默认 ./exports，"
                "可用 DBSKITER_EXPORT_DIR 配置）"
            ),
            parameters=[
                create_database_param(),
                ToolParameter(
                    name="output_path", type=ParameterType.STRING,
                    description="输出文件路径（限白名单目录内，csv/json/sql 后缀）",
                    required=True,
                ),
                ToolParameter(
                    name="table", type=ParameterType.STRING,
                    description="表名（与 sql 二选一）",
                ),
                ToolParameter(
                    name="sql", type=ParameterType.STRING,
                    description="查询语句（与 table 二选一）",
                ),
                ToolParameter(
                    name="format", type=ParameterType.STRING,
                    description="导出格式", default="csv",
                    enum=["csv", "json", "sql"],
                ),
            ],
            handler=handle_sql_export,
        ),
        category="sql",
    )
    _register(
        Tool(
            name="sql_schema",
            description="获取表结构详情（不传 table_name 则列出全部表名）",
            parameters=[
                create_database_param(),
                ToolParameter(
                    name="table_name", type=ParameterType.STRING,
                    description="表名（可选）",
                ),
            ],
            handler=handle_sql_schema,
        ),
        category="sql",
    )

    # ---- 诊断工具 ----
    _register(
        Tool(
            name="diagnose_realtime",
            description="实时诊断数据库当前负载与连接状态",
            parameters=[
                create_database_param(),
                ToolParameter(
                    name="threshold", type=ParameterType.INTEGER,
                    description="AAS 告警阈值", default=5,
                ),
            ],
            handler=handle_diagnose_realtime,
        ),
        category="diagnose",
    )
    _register(
        Tool(
            name="diagnose_slow_queries",
            description="分析 TOP 慢查询并给出优化建议",
            parameters=[
                create_database_param(),
                ToolParameter(
                    name="limit", type=ParameterType.INTEGER,
                    description="返回条数", default=10,
                ),
                ToolParameter(
                    name="min_time", type=ParameterType.NUMBER,
                    description="最小耗时（秒）", default=1.0,
                ),
            ],
            handler=handle_diagnose_slow_queries,
        ),
        category="diagnose",
    )
    _register(
        Tool(
            name="diagnose_sql",
            description="单条 SQL 深度诊断（执行计划/索引建议）",
            parameters=[
                create_database_param(),
                ToolParameter(
                    name="sql", type=ParameterType.STRING,
                    description="SQL 语句", required=True,
                ),
                ToolParameter(
                    name="params", type=ParameterType.OBJECT,
                    description="SQL 绑定参数（可选）",
                ),
            ],
            handler=handle_diagnose_sql,
        ),
        category="diagnose",
    )

    # ---- 监控工具 ----
    _register(
        Tool(
            name="monitor_health",
            description="数据库健康检查与评分",
            parameters=[create_database_param()],
            handler=handle_monitor_health,
        ),
        category="monitor",
    )
    _register(
        Tool(
            name="monitor_anomalies",
            description="指标异常检测（偏离基线/突增突降）",
            parameters=[
                create_database_param(),
                ToolParameter(
                    name="metric_types", type=ParameterType.ARRAY,
                    description="指标类型列表（可选，缺省全部）",
                ),
            ],
            handler=handle_monitor_anomalies,
        ),
        category="monitor",
    )

    # ---- 安全与锁工具 ----
    _register(
        Tool(
            name="security_audit",
            description="数据库安全全面审计（配置/权限/弱口令/登录安全）",
            parameters=[create_database_param()],
            handler=handle_security_audit,
        ),
        category="security",
    )
    _register(
        Tool(
            name="lock_analyze",
            description="锁分析综合报告（锁持有/等待链/死锁排查）",
            parameters=[create_database_param()],
            handler=handle_lock_analyze,
        ),
        category="security",
    )

    logger.info(f"MCP 工具注册完成，共 {len(registry.list_tools())} 个工具")
    return registry
