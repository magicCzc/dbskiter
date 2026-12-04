"""
MCP Server 测试

测试内容（不依赖真实数据库）：
1. 工具注册完整性（11 个收敛工具，无重名）
2. 参数校验逻辑（必填/类型/枚举）
3. 导出路径白名单（目录穿越拦截 + 扩展名校验）
4. 安全边界：sql_import 工具已移除（写操作不得暴露给 AI）

作者：MagiCzc
创建时间：2026-12-04
最后修改：2026-12-04
"""

import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from dbskiter.mcp_server.tools import (
    create_tool_registry,
    handle_sql_export,
    _resolve_export_path,
)
from dbskiter.mcp_server.registry import ParameterType


# 预期暴露的收敛工具清单（与 create_tool_registry 保持同步）
EXPECTED_TOOLS = {
    "sql_execute",
    "sql_validate",
    "sql_export",
    "sql_schema",
    "diagnose_realtime",
    "diagnose_slow_queries",
    "diagnose_sql",
    "monitor_health",
    "monitor_anomalies",
    "security_audit",
    "lock_analyze",
}


class TestToolRegistration:
    """测试工具注册完整性"""

    @pytest.fixture
    def registry(self):
        """创建已注册全部工具的注册表"""
        return create_tool_registry()

    def test_tool_count(self, registry):
        """工具总数必须为 11（收敛后的目标工具面）"""
        assert len(registry.list_tools()) == 11

    def test_tool_names(self, registry):
        """注册的工具名必须与预期清单完全一致"""
        actual = {t.name for t in registry.list_tools()}
        assert actual == EXPECTED_TOOLS

    def test_no_duplicate_names(self, registry):
        """注册表内不允许重名工具"""
        names = [t.name for t in registry.list_tools()]
        assert len(names) == len(set(names))

    def test_all_handlers_configured(self, registry):
        """每个工具都必须配置处理器"""
        for tool in registry.list_tools():
            assert tool.handler is not None, f"工具 {tool.name} 缺少处理器"

    def test_sql_import_removed(self, registry):
        """IMPORTANT: sql_import（写操作）不得出现在 MCP 工具面"""
        assert registry.get_tool("sql_import") is None

    def test_every_tool_has_database_param(self, registry):
        """所有工具都需要指定数据库别名"""
        for tool in registry.list_tools():
            param_names = {p.name for p in tool.parameters}
            assert "database" in param_names, f"工具 {tool.name} 缺少 database 参数"


class TestParamValidation:
    """测试参数校验逻辑"""

    @pytest.fixture
    def registry(self):
        """创建已注册全部工具的注册表"""
        return create_tool_registry()

    def test_missing_required_param(self, registry):
        """缺少必填参数时校验失败"""
        tool = registry.get_tool("sql_execute")
        valid, error = tool.validate_params({"database": "prod"})
        assert not valid
        assert "sql" in error

    def test_wrong_param_type(self, registry):
        """参数类型错误时校验失败"""
        tool = registry.get_tool("diagnose_realtime")
        valid, error = tool.validate_params(
            {"database": "prod", "threshold": "not_an_int"}
        )
        assert not valid
        assert "threshold" in error

    def test_enum_violation(self, registry):
        """枚举外的取值校验失败"""
        tool = registry.get_tool("sql_export")
        valid, error = tool.validate_params(
            {
                "database": "prod",
                "output_path": "out.xml",
                "format": "xml",
            }
        )
        assert not valid
        assert "format" in error

    def test_valid_params_pass(self, registry):
        """合法参数校验通过"""
        tool = registry.get_tool("sql_validate")
        valid, error = tool.validate_params(
            {"database": "prod", "sql": "SELECT 1"}
        )
        assert valid
        assert error is None


class TestExportPathWhitelist:
    """测试导出路径白名单（防目录穿越）"""

    def test_relative_path_within_root(self, tmp_path, monkeypatch):
        """白名单目录内的相对路径放行"""
        monkeypatch.setenv("DBSKITER_EXPORT_DIR", str(tmp_path))
        allowed, resolved, error = _resolve_export_path("orders.csv")
        assert allowed
        assert error is None
        # 用 Path 归属校验而非字符串前缀，避免 Windows 路径大小写差异
        assert Path(resolved).resolve().parent == tmp_path.resolve()

    def test_traversal_blocked(self, tmp_path, monkeypatch):
        """../ 目录穿越被拦截"""
        monkeypatch.setenv("DBSKITER_EXPORT_DIR", str(tmp_path))
        allowed, _, error = _resolve_export_path("../escape.csv")
        assert not allowed
        assert "白名单" in error

    def test_absolute_path_outside_root_blocked(self, tmp_path, monkeypatch):
        """白名单外的绝对路径被拦截"""
        monkeypatch.setenv("DBSKITER_EXPORT_DIR", str(tmp_path))
        outside = Path(tempfile.gettempdir()) / "outside.csv"
        allowed, _, error = _resolve_export_path(str(outside))
        assert not allowed
        assert "白名单" in error

    def test_bad_extension_blocked(self, tmp_path, monkeypatch):
        """扩展名不在 csv/json/sql 白名单内被拦截"""
        monkeypatch.setenv("DBSKITER_EXPORT_DIR", str(tmp_path))
        allowed, _, error = _resolve_export_path("malicious.exe")
        assert not allowed
        assert "扩展名" in error


class TestExportReadOnlyGate:
    """IMPORTANT 回归测试：导出通道不得执行写操作"""

    def test_write_sql_rejected(self, tmp_path, monkeypatch):
        """DELETE/UPDATE 等 SQL 借导出执行时被无条件拒绝"""
        import asyncio

        monkeypatch.setenv("DBSKITER_EXPORT_DIR", str(tmp_path))
        for write_sql in ("DELETE FROM users WHERE id = 1", "UPDATE users SET id = 1"):
            result = asyncio.run(
                handle_sql_export(
                    {
                        "database": "any",
                        "sql": write_sql,
                        "output_path": "out.csv",
                    }
                )
            )
            assert not result.get("success"), write_sql
            assert "只读" in result["error"], write_sql

    def test_readonly_sql_passes_gate(self, tmp_path, monkeypatch):
        """SELECT 语句通过只读闸门（后续在连接器阶段因无库而失败属预期）"""
        import asyncio

        monkeypatch.setenv("DBSKITER_EXPORT_DIR", str(tmp_path))
        result = asyncio.run(
            handle_sql_export(
                {
                    "database": "any",
                    "sql": "SELECT 1",
                    "output_path": "out.csv",
                }
            )
        )
        # SELECT 通过闸门后进入连接器/导出阶段；无真实库时失败点不在闸门
        assert "只读" not in str(result.get("error", ""))


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
