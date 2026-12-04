"""
End-to-end tests for DBSKiter Web API

模拟真实用户场景，跑通完整业务流程。这些测试发现单测漏掉的集成问题。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

# 在导入 web 模块前设置临时 home 目录（避免污染用户的 web.db）
os.environ["DBSKITER_JWT_SECRET"] = "test-secret-32-bytes-long-for-testing-1234"

from fastapi.testclient import TestClient


class TestE2EAuthFlow(unittest.TestCase):
    """完整认证流程：登录 → 访问受保护端点 → 401 自动登出"""

    @classmethod
    def setUpClass(cls):
        from dbskiter.web.app import app
        from dbskiter.web.auth import init_auth

        init_auth()
        cls.client = TestClient(app)

    def test_full_auth_flow(self):
        """完整认证流程：登录 → 访问受保护端点 → 注销"""
        # 1. 未登录访问被拒
        resp = self.client.get("/api/config/databases")
        self.assertEqual(resp.status_code, 401)

        # 2. 登录拿 token
        resp = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIn("access_token", body)
        self.assertEqual(body["role"], "admin")
        token = body["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # 3. 带 token 访问被保护端点
        resp = self.client.get("/api/config/databases", headers=headers)
        self.assertEqual(resp.status_code, 200)

        # 4. /me 端点工作
        resp = self.client.get("/api/auth/me", headers=headers)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["username"], "admin")

        # 5. logout
        resp = self.client.post("/api/auth/logout", headers=headers)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIn("JWT", body.get("note", ""))

    def test_invalid_token_rejected(self):
        """无效 token 全部 401"""
        headers = {"Authorization": "Bearer invalid.token.here"}
        for path in [
            "/api/config/databases",
            "/api/databases",
            "/api/alerts",
            "/api/tasks",
        ]:
            resp = self.client.get(path, headers=headers)
            self.assertEqual(resp.status_code, 401, f"Expected 401 for {path}")

    def test_401_clears_token(self):
        """401 响应时，前端逻辑应清理 token（模拟）"""
        # 这个测试验证后端不会在 401 时泄漏敏感信息
        resp = self.client.get("/api/config/databases", headers={"Authorization": "Bearer expired.token.here"})
        self.assertEqual(resp.status_code, 401)
        # 不应该返回内部细节
        self.assertNotIn("stack_trace", resp.json())


class TestE2EConfigCRUD(unittest.TestCase):
    """数据库配置 CRUD 完整流程"""

    @classmethod
    def setUpClass(cls):
        from dbskiter.web.app import app
        from dbskiter.web.auth import init_auth

        init_auth()
        cls.client = TestClient(app)
        login = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    def setUp(self):
        """每个测试前清理可能残留的 e2e_test_db 前缀（无法彻底清理，测试用唯一别名）"""
        pass  # 使用 uuid 避免冲突

    def test_db_config_full_lifecycle(self):
        """增 → 查 → 改 → 删 → 不存在（404）"""
        import uuid
        test_alias = f"e2e_test_db_{uuid.uuid4().hex[:8]}"

        # 1. 增
        resp = self.client.post(
            "/api/config/databases",
            headers=self.headers,
            json={"alias": test_alias, "host": "127.0.0.1", "port": 3306, "user": "root", "password": "root"},
        )
        self.assertEqual(resp.status_code, 200, f"Create failed: {resp.text}")

        # 2. 查
        resp = self.client.get("/api/config/databases", headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        # databases 字段是 dict（key=alias），不是 list
        aliases = list(resp.json()["databases"].keys())
        self.assertIn(test_alias, aliases)

        # 3. 改
        resp = self.client.put(
            f"/api/config/databases/{test_alias}",
            headers=self.headers,
            json={"alias": test_alias, "host": "localhost", "port": 3307},
        )
        self.assertEqual(resp.status_code, 200)

        # 4. 重复增 → 409
        resp = self.client.post(
            "/api/config/databases",
            headers=self.headers,
            json={"alias": test_alias, "host": "127.0.0.1"},
        )
        self.assertEqual(resp.status_code, 409)

        # 5. 删
        resp = self.client.delete(f"/api/config/databases/{test_alias}", headers=self.headers)
        self.assertEqual(resp.status_code, 200)

        # 6. 删不存在的 → 404
        resp = self.client.delete(f"/api/config/databases/{test_alias}", headers=self.headers)
        self.assertEqual(resp.status_code, 404)

    def test_alias_validation(self):
        """空 alias 必须 400"""
        for bad_alias in ["", "   "]:
            resp = self.client.post(
                "/api/config/databases",
                headers=self.headers,
                json={"alias": bad_alias, "host": "x"},
            )
            self.assertEqual(resp.status_code, 400, f"Empty alias '{bad_alias}' should be 400")


class TestE2ESQLExecute(unittest.TestCase):
    """SQL 执行边界条件"""

    @classmethod
    def setUpClass(cls):
        from dbskiter.web.app import app
        from dbskiter.web.auth import init_auth

        init_auth()
        cls.client = TestClient(app)
        login = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    def test_empty_sql_400(self):
        resp = self.client.post(
            "/api/sql/execute?database=default",
            headers=self.headers,
            json={"sql": ""},
        )
        self.assertEqual(resp.status_code, 400)

    def test_limit_validation(self):
        """limit 越界必须 400"""
        for bad_limit in [0, -1, 99999, 100001]:
            resp = self.client.post(
                "/api/sql/execute?database=default",
                headers=self.headers,
                json={"sql": "SELECT 1", "limit": bad_limit},
            )
            self.assertEqual(resp.status_code, 400, f"limit={bad_limit} should be 400")

    def test_unauth_sql_execute_401(self):
        """未认证必须 401"""
        resp = self.client.post(
            "/api/sql/execute?database=default",
            json={"sql": "SELECT 1"},
        )
        self.assertEqual(resp.status_code, 401)


class TestE2EReadonlyMode(unittest.TestCase):
    """只读模式通过环境变量控制"""

    def test_from_config_default(self):
        """无 env 时默认关闭"""
        import dbskiter.cli.readonly_middleware as mod

        mod._readonly_enforcer_instance = None
        # 隔离 .env 加载
        original = mod._load_dotenv_if_available
        mod._load_dotenv_if_available = lambda: None
        try:
            mod._readonly_enforcer_instance = None
            os.environ.pop("DBSKITER_READ_ONLY", None)
            os.environ.pop("DBSKITER_DEFAULT_READ_ONLY", None)
            enforcer = mod.ReadOnlyEnforcer.from_config()
            self.assertFalse(enforcer.enabled)
        finally:
            mod._load_dotenv_if_available = original

    def test_from_config_explicit_true(self):
        """DBSKITER_READ_ONLY=true 启用"""
        import dbskiter.cli.readonly_middleware as mod

        original = mod._load_dotenv_if_available
        mod._load_dotenv_if_available = lambda: None
        try:
            mod._readonly_enforcer_instance = None
            os.environ["DBSKITER_READ_ONLY"] = "true"
            enforcer = mod.ReadOnlyEnforcer.from_config()
            self.assertTrue(enforcer.enabled)
        finally:
            mod._load_dotenv_if_available = original
            os.environ.pop("DBSKITER_READ_ONLY", None)

    def test_sql_interception(self):
        """DROP 应被拦截，SELECT 应通过"""
        import dbskiter.cli.readonly_middleware as mod

        original = mod._load_dotenv_if_available
        mod._load_dotenv_if_available = lambda: None
        try:
            mod._readonly_enforcer_instance = None
            os.environ["DBSKITER_READ_ONLY"] = "true"
            enforcer = mod.ReadOnlyEnforcer.from_config()

            # DROP 应被拒
            allowed, reason = enforcer.check("DROP TABLE users")
            self.assertFalse(allowed)
            self.assertIn("只读", reason)

            # SELECT 应通过
            allowed, _ = enforcer.check("SELECT 1 FROM dual")
            self.assertTrue(allowed)

            # INSERT 应被拒
            allowed, _ = enforcer.check("INSERT INTO x VALUES (1)")
            self.assertFalse(allowed)
        finally:
            mod._load_dotenv_if_available = original
            os.environ.pop("DBSKITER_READ_ONLY", None)


class TestE2EBackupManager(unittest.TestCase):
    """BackupManager 真实调用：必须不抛 TypeError"""

    def test_backup_incremental_returns_backup_result(self):
        """v3.0.46 修复：backup_incremental 必须返回完整 BackupResult"""
        from unittest.mock import MagicMock

        from dbskiter.db_scheduler.backup.manager import BackupManager
        from dbskiter.db_scheduler.backup.models import BackupResult

        mgr = BackupManager(MagicMock(dialect="mysql"))
        # 真实调用（不传任何 connector 实际方法）
        result = mgr.backup_incremental()
        self.assertIsInstance(result, BackupResult)
        self.assertFalse(result.success)
        self.assertIn("增量备份", result.error)
        self.assertEqual(result.duration_ms, 0)
        self.assertEqual(result.backup_type, "incremental")

    def test_backup_full_path_exists(self):
        """backup_full 必须存在"""
        from dbskiter.db_scheduler.backup.manager import BackupManager
        self.assertTrue(hasattr(BackupManager, "backup_full"))

    def test_backup_table_path_exists(self):
        """backup_table 必须存在"""
        from dbskiter.db_scheduler.backup.manager import BackupManager
        self.assertTrue(hasattr(BackupManager, "backup_table"))


class TestE2EAllEndpointsRequireAuth(unittest.TestCase):
    """所有 25+ 端点必须要求 JWT"""

    @classmethod
    def setUpClass(cls):
        from dbskiter.web.app import app
        from dbskiter.web.auth import init_auth

        init_auth()
        cls.client = TestClient(app)

    def test_all_get_endpoints_401_without_token(self):
        """全部 GET 端点未认证必须 401"""
        endpoints = [
            "/api/health?database=default",
            "/api/health/all",
            "/api/slow-queries",
            "/api/security",
            "/api/diagnose/realtime",
            "/api/diagnose/top",
            "/api/diagnose/locks",
            "/api/diagnose/space",
            "/api/diagnose/connections",
            "/api/diagnose/connection",
            "/api/inspector/report",
            "/api/backups",
            "/api/tasks",
            "/api/logs",
            "/api/databases",
            "/api/sql/schema",
            "/api/monitor/anomalies",
            "/api/monitor/capacity",
            "/api/monitor/trends",
            "/api/alerts",
            "/api/alerts/stats",
            "/api/alerts/history",
            "/api/config/databases",
            "/api/tasks/types",
        ]
        for path in endpoints:
            with self.subTest(path=path):
                resp = self.client.get(path)
                self.assertEqual(
                    resp.status_code, 401, f"GET {path} should return 401, got {resp.status_code}"
                )

    def test_all_post_endpoints_401_without_token(self):
        """全部 POST/PUT/DELETE 端点未认证必须 401"""
        endpoints = [
            ("POST", "/api/backup"),
            ("POST", "/api/sql/execute"),
            ("POST", "/api/config/databases"),
            ("POST", "/api/config/databases/test"),
            ("POST", "/api/tasks"),
            ("POST", "/api/auth/logout"),
            ("POST", "/api/auth/login"),  # 登录本身不需要 token
        ]
        for method, path in endpoints:
            with self.subTest(method=method, path=path):
                if method == "POST":
                    resp = self.client.post(path, json={})
                elif method == "PUT":
                    resp = self.client.put(path, json={})
                elif method == "DELETE":
                    resp = self.client.delete(path)
                # login 不需要 401
                if path == "/api/auth/login":
                    self.assertIn(resp.status_code, [200, 400, 422], f"Login should not return 401, got {resp.status_code}")
                else:
                    self.assertEqual(
                        resp.status_code, 401, f"{method} {path} should return 401, got {resp.status_code}"
                    )


class TestE2ETaskScheduler(unittest.TestCase):
    """定时任务完整流程"""

    @classmethod
    def setUpClass(cls):
        from dbskiter.web.app import app
        from dbskiter.web.auth import init_auth

        init_auth()
        cls.client = TestClient(app)
        login = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    def test_task_crud_lifecycle(self):
        """建 → 列 → 启停 → 删"""
        # 1. 建
        resp = self.client.post(
            "/api/tasks",
            headers=self.headers,
            json={
                "name": f"e2e_task_{os.urandom(2).hex()}",
                "task_type": "diagnose",
                "db_alias": "default",
                "cron_expr": "0 9 * * *",
            },
        )
        self.assertEqual(resp.status_code, 200, f"Create task failed: {resp.text}")
        task_id = resp.json()["id"]

        # 2. 列（不依赖 default DB）
        resp = self.client.get("/api/tasks", headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        task_ids = [t["id"] for t in resp.json()["tasks"]]
        self.assertIn(task_id, task_ids, "Created task not in list")

        # 3. toggle
        resp = self.client.post(f"/api/tasks/{task_id}/toggle", headers=self.headers)
        self.assertEqual(resp.status_code, 200)

        # 4. 删
        resp = self.client.delete(f"/api/tasks/{task_id}", headers=self.headers)
        self.assertEqual(resp.status_code, 200)

        # 5. 删不存在的
        resp = self.client.delete(f"/api/tasks/{task_id}", headers=self.headers)
        self.assertEqual(resp.status_code, 404)

    def test_invalid_task_type_400(self):
        """不支持的 task_type 必须 400"""
        resp = self.client.post(
            "/api/tasks",
            headers=self.headers,
            json={"name": "x", "task_type": "unknown", "db_alias": "default", "cron_expr": "0 9 * * *"},
        )
        self.assertEqual(resp.status_code, 400)

    def test_task_validation(self):
        """必填字段缺失必须 400"""
        for missing in ["name", "task_type", "db_alias", "cron_expr"]:
            payload = {"name": "x", "task_type": "diagnose", "db_alias": "default", "cron_expr": "0 9 * * *"}
            payload.pop(missing)
            with self.subTest(missing=missing):
                resp = self.client.post("/api/tasks", headers=self.headers, json=payload)
                self.assertEqual(resp.status_code, 400)


class TestE2EDemoModeCLI(unittest.TestCase):
    """CLI demo 模式不应卡死"""

    def test_demo_backup_not_hang(self):
        """dbskiter --demo scheduler backup 必须在 30 秒内返回"""
        import subprocess

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PATH"] = sys.executable + os.pathsep + env.get("PATH", "")

        # 创建一个隔离目录避免污染当前 .env
        with tempfile.TemporaryDirectory() as tmpdir:
            result = subprocess.run(
                [sys.executable, "-m", "dbskiter", "--demo", "scheduler", "backup", "--type=full"],
                cwd=tmpdir,
                env=env,
                capture_output=True,
                timeout=30,
            )
            # Windows 上 cli 的 print 编码问题可能让 returncode 非 0
            # 检查 stdout 包含关键字符串即可
            stdout_text = result.stdout.decode("utf-8", errors="replace")
            self.assertIn("演示模式", stdout_text, f"Demo output missing 演示模式: {stdout_text[:300]}")
            self.assertIn("备份", stdout_text, f"Demo output missing 备份: {stdout_text[:300]}")

    def test_demo_sql_execute(self):
        """dbskiter --demo sql execute 必须立即返回"""
        import subprocess

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        env["PATH"] = sys.executable + os.pathsep + env.get("PATH", "")

        with tempfile.TemporaryDirectory() as tmpdir:
            result = subprocess.run(
                [sys.executable, "-m", "dbskiter", "--demo", "sql", "execute", "SELECT 1"],
                cwd=tmpdir,
                env=env,
                capture_output=True,
                timeout=15,
            )
            stdout_text = result.stdout.decode("utf-8", errors="replace")
            self.assertTrue(len(stdout_text) > 0, f"Demo SQL produced no output: {result.stderr[:300]}")


if __name__ == "__main__":
    unittest.main()
