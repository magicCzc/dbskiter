# 更新日志

所有 DBSKiter 版本的显著变更都会记录在此文件中。

格式参考 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.0.0/)。

## [3.1.0] - 2026-12-04

### 🏗️ 架构收编
- **MCP Server 收编进主包**：独立仓库 `dbskiter-mcp-server`（停在 v1.3.2，依赖锁定 `dbskiter>=2.1.0`）合并为 `dbskiter.mcp_server` 子包，消除跨仓版本漂移；`pip install "dbskiter[mcp]"` 一处安装，入口 `dbskiter-mcp` / `python -m dbskiter.mcp_server`

### 🔒 安全加固
- **MCP 工具面收敛**：40+ 工具收敛为 11 个高频组合工具，降低 AI 客户端认知负担
- **移除 `sql_import` 工具**：数据导入是纯写操作路径（直调 `import_csv/import_json/import_sql`，未经只读检查、注入检测与审计），不得暴露给 AI 助手
- **`sql_export` 路径白名单**：输出路径强制位于 `DBSKITER_EXPORT_DIR`（默认 `./exports`）内，拦截 `../` 穿越与任意位置写文件；扩展名限 csv/json/sql
- **`sql_export` 只读闸门**：sql 路径无条件要求只读语句（SELECT/SHOW/DESC/EXPLAIN），拦截写操作借导出通道绕过只读防线（原独立仓版本无此校验）
- **`sql_execute` 接入安全链**：统一走 `MCPSecurityWrapper`（只读强制 → SQL 解析 → 风险评估 → CRITICAL 需 force → 审计日志），替代此前直调 `SQLMasterSkill.execute` 的路径

### 🧹 清理
- **删除 `dbskiter/shared/mysql_aas_calculator_v2.py`**（1005 行死代码，无真实消费者，原定 v4.0/2026-12-31 移除，提前执行）；同步删除 `tests/test_mysql_aas_calculator_v2.py`，`test_mysql_aas_calculator.py` 重指到业务实际使用的 V1 实现
- **激活 `mcp_integration.py`**：`MCPSecurityWrapper` 从死代码（全仓库零调用）变为 MCP SQL 执行的统一安全入口

### 📝 文档
- README MCP 集成章节更新为单包安装方式，注明 11 个安全工具与白名单机制
- `docs/faq.md`、`docs/guides/migration-v3-to-v4.md` 同步 AAS v2 移除状态

### 🧪 测试
- 新增 `tests/test_mcp_server.py`（16 个用例）：工具注册完整性、参数校验、导出路径白名单（目录穿越/绝对路径/扩展名）、导出只读闸门回归、`sql_import` 移除回归

### 🐛 Bug 修复
- **`SecurityExecutor._do_execute` 误传 `database` 关键字参数**：`UnifiedConnector.execute(sql, params)` 不接受该参数，任何经安全链执行的 SQL 都会 TypeError（存量死代码 Bug，随 MCP 安全链接入首次真实运行时发现）
- **`SecurityExecutor` 执行后对 `QueryResult` 做 item 赋值**：返回对象未转 dict 导致 `'QueryResult' object does not support item assignment`；`_do_execute` 现返回标准结果字典（兼容 `_record_audit` 的 row_count/execution_time 消费）
- **`MCPSecurityWrapper.close()` 调用不存在的 `SecurityExecutor.close`**：改为下钻关闭其持有的 AuditLogger（SQLite 连接），其余无状态组件跳过

### 🧪 真实运行验证
- CLI demo 模式：`--version`（3.1.0）/ `sql execute` / `monitor health` / `diagnose realtime` 全部通过
- MCP 协议端到端（SQLite 真实执行）：initialize（serverInfo 版本 3.1.0）→ tools/list（11 工具，schema 元校验通过）→ `sql_execute SELECT` 真实返回数据 → `CREATE/DELETE` 被只读链拦截 → 审计日志落库 → 优雅退出
- 修复 `tools/list` inputSchema 中属性级布尔 `required` 不符合 JSON Schema 规范导致的 mcp SDK 元校验拒绝（改为顶层 required 数组）
- serverInfo 版本号改为主包真实版本（此前透传 mcp 库版本）

## [3.0.46] - 2026-08-03

### 🧪 测试质量
- **修复 `tests/test_security.py` 3 个 pre-existing 失败**：测试用旧版 `is_injection`/`pattern_matched` API + `.env` 污染问题
  - 用 `db_security.sql_injection_detector` (dict API) 替代 `sql_master.security_checker` (object API)
  - 新增 `_clean_env_for_security_test` helper：monkeypatch `_load_env_values` 防止 `.env` 干扰测试预期
  - 修后 40/40 test_security 全过

### 🔧 代码质量
- **`datetime.utcnow()` 替换为 `datetime.now(timezone.utc)`**（Python 3.12+ 推荐写法，兼容 3.8+）：影响 4 个 web 文件 13 处调用
- **CLI commands unused imports 清理**（`autoflake` 风格）：`sql.py`/`scheduler.py`/`lock.py`/`monitor.py`

### 🚀 体验优化
- **`dbskiter init --quick` 零摩擦模式**：检测现有 `.env` 直接使用，无则自动生成 demo 配置 + 启动指南
- **Demo 模式 backup 不再卡死**：`dbskiter --demo scheduler backup` 之前会卡 120 秒，现在立即返回 mock 结果（生成假 `.sql` 文件 + SHA256 校验）
- **README "5 分钟跑起来" 教程**：从安装到 AI 集成的完整路径

### 🧪 测试
- **e2e 测试套件**（`tests/test_e2e.py`）：21 个 e2e + 35 subtests，模拟真实用户流程：
  - 完整 JWT 鉴权流（登录/访问/401/注销）
  - 数据库配置 CRUD 生命周期
  - SQL execute 边界条件
  - 只读模式 env 切换
  - BackupManager 真实调用（防 `TypeError` 回归）
  - 25+ 端点 100% 鉴权覆盖验证
  - 定时任务 CRUD
  - CLI demo 模式不卡死

### 🔒 安全加固
- **API 端点强制鉴权**：`api.py`、`alerter.py`、`scheduler.py` 所有 30+ 端点添加 `Depends(require_user)`，未认证请求返回 401
- **JWT 前端注入**：`api/index.ts` 请求包装器自动添加 `Authorization: Bearer <token>` 头，从 `localStorage` 读取 token
- **401 自动登出**：`api/index.ts` 检测 401 响应时自动清理 token 并跳转登录页，避免过期会话留下错误状态
- 修复参数顺序导致的 Python 语法错误

### 🐛 Bug 修复
- **`backup_incremental` 崩溃修复**：`BackupManager` 缺少 `backup_incremental()` 方法导致 `AttributeError`，新增方法返回清晰的错误提示（补传 `duration_ms` 和 `backup_type` 字段避免 `BackupResult.__init__` 报错）
- **`backup_incremental` 选项同步移除**：`scheduler.py` 备份子命令和 `skill.py` 文档串移除"incremental"选项，避免误导用户
- **路由函数遮蔽**：`api.py` 路由函数 `test_connection` 与 import 同名（导致 `test_connection(database)` 实际是路由函数自调），重命名为 `diagnose_test_connection`
- **版本号一致性**：`app.py` 中 `version` 从 `3.0.44` 统一为 `3.0.45`

### ♻️ 重构
- **`is_readonly_mode()` 集中化**：`sql.py`、`scheduler.py`、`lock.py`、`mcp_integration.py` 中 7 处重复的 `is_readonly_mode()` + `ReadOnlyEnforcer(enabled=...)` 模式统一为 `ReadOnlyEnforcer.from_config()`，消除代码重复
- **Mock 路由重构**：`mock/index.ts` 中 30+ 分支的 if-else 链替换为结构化 `RouteMatcher[]` 路由表，提升可维护性
- **Mock 路由顺序修复**：把 `/api/tasks/{id}/toggle` 正则匹配上移到通用 POST/DELETE 匹配器之前，避免被通用匹配器拦截
- **Mock 告警历史数据**：`/api/alerts/history` 新增 `mockAlertHistory()` 函数，返回包含历史 resolved 告警的完整时间序列，与 `/api/alerts` 当前 open 告警区分
- **v3.0.45 备份 Mixin `@staticmethod` 回归修复**：`backup_incremental()` 返回 `BackupResult` 时补传 `duration_ms` 和 `backup_type` 字段，避免 `TypeError: missing required argument` 崩溃

### 🧹 清理
- **删除 v2 弃用文件**：移除 `sql_injection_detector_v2.py`、`sensitive_data_scanner_v2.py`、`security_executor_v2.py`、`sql_rewriter_v2.py` 四个 V2 版本文件（已标记弃用，原定 v4.0 移除）
- **删除 PageHeader 死代码**：`PageHeader.vue` 未被任何 view 引用，删除以减少维护负担
- **`/api/tasks` 路由冲突修复**：`api.py` 和 `scheduler.py` 都有 `GET /api/tasks` 端点，删除 `api.py` 的（依赖 default DB），保留 `scheduler.py` 的（从 web.db 读取，全局视角）
- **DetachedInstance 修复**：`web/scheduler.py:list_tasks` 改为在 session 内提取所有属性，避免 session 关闭后访问 detached 实例崩溃
- **`scheduler.add_job` 错误传播**：cron 表达式无效时不再静默 200，而是返回 `success: False` 加明确错误信息
- **`/api/auth/logout` 行为说明**：明确返回 JWT 无状态的说明（token 在到期前仍有效，需客户端清除）
- **CI 部署目录分离**：`deploy-web.yml` 部署到 `gh-pages-tmp/ui/demo/` 子目录，避免覆盖真实 `web/static/` 目录

### 📝 文档
- **审计日志措辞修正**：`README.md` 中"不可变记录"修正为"持久化记录"，如实反映 SQLite 存储的特性

## [3.0.45] - 2026-07-31

### 🔒 安全加固
- **JWT 密钥强制**：新增 `DBSKITER_REQUIRE_JWT_SECRET=1` 环境变量，生产环境未设置密钥时拒绝启动
- **CORS 显式配置**：`DBSKITER_CORS_ORIGINS` 环境变量替代通配符 `*`，支持多域名列表；显式控制 `allow_credentials`
- **XSS 防护**：SQL 执行接口 `/sql/execute` 从 Query 参数改为 Body 参数（JSON），避免 URL 中记录 SQL 内容

### 🐛 Bug 修复
- **备份 Mixin 架构**：修复 8 个 Mixin 文件中 17 个方法缺少 `@staticmethod` 装饰器导致的运行时错误；补全 8 个文件缺失的 `import os`/`import subprocess`/`import hashlib`/`from datetime import date` 等依赖
- **调度器事件循环泄漏**：`collector.py` 替换 `asyncio.get_event_loop().run_in_executor()` 为 `asyncio.to_thread()`，消除线程上下文中的事件循环引用错误
- **ORM detached instance**：`scheduler.py` `_add_job_to_scheduler` 将 ORM 属性提前缓存到本地变量，避免 session 关闭后访问 detached 对象
- **路由命名冲突**：`delete_db_config` 路由更名为 `remove_db_config`，移除冗余的 `db_delete_config` 别名
- **api.py 重复 import**：清理模块级和行内惰性 import 重复，修复 `remove_db_config` 路由体中调用的错误函数名

### ♻️ 重构
- **scheduler 去 subprocess**：`scheduler.py` 移除 `_run_cli_sync` 方法，改用 `connector_helper.run_skill` 直接进程内调用 Skill 类，消除子进程开销和跨平台兼容问题
- **webui 缓存精细化**：按端点前缀设置不同 TTL（health 10s / 诊断 30s / 配置 60s / schema 120s），替代全局 30s 一刀切
- **localStorage 工具类**：抽取 `webui/src/utils/storage.ts`，提供类型安全 `get<T>()`/`set()`/`remove()` 及带过期时间 `getWithExpiry()`/`setWithExpiry()` 支持，9 个原始 `localStorage` 调用点全部迁移
- **MetricHistory TTL**：`database.py` 新增 `cleanup_old_metrics()`，`collector.py` 每 24 轮采集（~2h）自动清理 30 天前旧指标

### 📝 文档
- **MkDocs nav 完整性**：补齐 22 个缺失页面到 `mkdocs.yml`（API 参考、源码参考、视频脚本、英文示例等），`mkdocs build --strict` 零警告通过
- **配置示例**：`.env.example` 新增 Web UI 安全配置节（JWT 密钥、CORS 域名）

### 🔧 依赖
- 新增 `web` optional-deps 组：`pyjwt>=2.8.0`、`werkzeug>=3.0.0`、`apscheduler>=3.10.0`

### 🐛 Bug 修复
- 修复 WebUI 构建失败：`StatusTag.vue` 中 `colorMap` 对象字面量存在重复的 `disabled` 属性，导致 TypeScript 严格模式报错 TS1117

### 🏗️ 重构
- 更新 CI 工作流：`actions/checkout@v4` → `@v5`，`actions/setup-node@v4` → `@v5`
- CI 增加 `main` 分支 push 触发器

### 🧹 仓库清理
- 删除空目录 `web/`、`docs/archive/`
- 删除已追踪的遗留二进制文件 `image.png`（246KB）
- 移动中文文档到 `docs/guides/`，修复所有引用链接
- 替换 `setup.py` 为 shim（兼容旧版 pip），配置迁移到 `pyproject.toml`
- 删除重复的 `.coveragerc`（已合并到 `pyproject.toml`）
- 清理 `.gitignore`：删除重复条目，补充缺失覆盖
- 替换 `requirements.txt` 为依赖说明（指向 `pyproject.toml`）
- 删除本地已合并的 feature 分支

## [3.0.43] - 2026-07-24

### 🐛 Bug 修复
- 同步版本号到 3.0.43（之前 `__init__.py` 卡在 3.0.34）
- 同步 README.md 测试用例数（1,370+ → 1,641）
- 清理 D 状态文件（`dbskiter/cli/commands/diagnose.py` 已迁移到 `diagnose_pkg.py`）

### 📝 文档
- 补全 v3.0.41、v3.0.42 详细变更条目
- 同步文档与代码版本

## [3.0.42] - 2026-07-23

### 🐛 Bug 修复
- 修复 `url_parser` 缺失端口的解析问题，添加无端口 URL 测试用例

## [3.0.41] - 2026-07-22

### 🐛 Bug 修复
- 在 `DiagnoseSkill` / `SecuritySkill` / `InspectorSkill` 中实现正确的 `close()` 方法
- 修复 `resource_manager` 连接池问题
- 添加 CHANGELOG v3.0.30-3.0.40 历史记录

## [3.0.30-3.0.40] - 2026-07-21 to 2026-07-22

### 🐛 Bug 修复 (v3.0.40)
- 修复 config.py 中 @dataclass 与手动 __init__ 冲突，移除 50 行死代码
- 移除 Config 类中的 DEFAULTS/ENV_MAPPING 死代码

### ✨ 新增 (v3.0.36-v3.0.39)
- 配置系统新增 --url 连接字符串（mysql://root@localhost/test）
- 配置系统新增 --password-stdin（安全密码输入）
- 配置系统新增 --profile 和 --env 参数
- 7 种数据库全部支持专用备份（MySQL/PG/SQLite/Oracle/MSSQL/CH/Generic）

### ♻️ 重构 (v3.0.34-v3.0.35)
- report_generator.py 从 2427 行降到 909 行（HTML 模板抽取到 templates.py）
- 5 个 V2 文件重命名为清晰名称，旧文件保留向后兼容
- 添加 DeprecationWarning 到 V2 文件

### 🧪 测试 (v3.0.32)
- 新增 207 个测试用例
- 6 个 0% 覆盖模块提升到 60-100%（sql_validator 99%, host_mapping 92%, schema_detector 93%）
- 总测试数从 762 增长到 1000

### 📝 文档 (v3.0.30-v3.0.34)
- MkDocs 文档站点部署到 GitHub Pages
- 新增配置指南（docs/configuration.md）
- CHANGELOG 更新到 v3.0.40

## [3.0.29] - 2026-07-21

### 🐛 Bug 修复
- 修复 13 处裸 `except:` 为 `except Exception:`，防止捕获 `KeyboardInterrupt` / `SystemExit`
- 修复 5 个测试失败（CLI 命令导入、模块响应函数 re-export、V2/V3 引用清理）
- 修复 `sql` 命令别名 Bug（导致 `dbskiter sql execute` 命令双倍展开）

### ✨ 新增
- Docker 支持（Dockerfile + docker-compose，包含 MySQL/PG/ClickHouse/MSSQL）
- GitHub Actions CI/CD 4 阶段工作流（test/benchmark/integration/publish）
- Pre-commit 钩子（black + flake8 + bare except 检测）
- MkDocs 文档站点（15 个页面，Material 主题）
- 4 个性能基准测试用例
- 3 个 Docker 数据库集成测试
- 覆盖率检查（当前 25%，阈值 20%）

### ♻️ 重构
- `report_generator.py` (2668行) 拆分为 `report_generator/` 包
- `backup.py` (2328行) 拆分为 `backup/` 包

### 📝 文档
- README 更新（生产就绪状态表）
- docs/README.md 更新（案例状态）
- AI 集成指南更新（版本号）

### 🔧 其他
- 6 个 CLI 命令文件添加类型注解
- 修复 SQL 指纹测试 14 个 + SQL 验证测试 1 个

## [3.0.24] - 2026-06-17

### 🐛 Bug 修复
- 修复 6 个 Bug
- 新增 LICENSE
- CLI 风格化
- Mock 测试支持

## [3.0.20] - 2026-06-15

### ✨ 新增
- config/history/shell-setup 命令
- 计时器模块

## [3.0.19] - 2026-06-13

### ✨ 新增
- Tab 补全支持
- 新增命令

## [3.0.0] - 2026-04-29

### 🎉 主要重构
- 新增 ClickHouse/MSSQL/SQLite 支持
- 新增 Generic 驱动（自动能力探测）
- 完成项目模块化重构
- 引入"6 + N"双层驱动架构

## [2.0.0] - 2026-04-16

### 🎉 首个生产版本
- 数据库 AIOps 运维工具集
- 8 大核心 Skill：诊断、监控、安全、调度、SQL 执行、巡检、锁分析、SQL 审核
- 支持 MySQL、Oracle、PostgreSQL
- CLI 命令行工具
- 环境变量配置

---

## 版本命名规则

本项目使用 [语义化版本](https://semver.org/lang/zh-CN/)：
- **主版本号**：不兼容的 API 修改
- **次版本号**：向下兼容的功能性新增
- **修订号**：向下兼容的问题修正

## 维护者

- [MagiCzc](https://github.com/magicCzc) - 项目创始人

## 贡献者

感谢所有为 DBSKiter 做出贡献的开发者！