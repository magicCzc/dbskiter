/**
 * Mock API 路由分发器
 *
 * 根据 URL 路径分发到对应的 mock 数据生成函数
 * 在 vite.config.ts 中通过 VITE_DEMO_MODE 环境变量控制是否启用
 *
 * 路由匹配规则:
 *   - 支持精确路径匹配 (path === '/api/status')
 *   - 支持前缀匹配 (path.startsWith('/api/health'))
 *   - 支持正则匹配 (path.match(/\/api\/tasks\/\d+\/toggle/))
 *   - 支持方法限定 (前三位匹配时检查 method)
 *   - 按注册顺序优先匹配，越精确的规则越靠前
 */

import type { SqlExecuteResponse, SchemaResponse, TrendResponse } from '@/types'
import {
  mockDelay,
  mockHealth, mockAllHealth,
  mockSlowQueries, mockSecurity,
  mockRealtimeDiagnose, mockTopSql, mockLocks, mockSpace, mockConnections,
  mockAnomalies, mockCapacity, mockTrends, mockInspectorReport,
  mockBackups, mockCreateBackup, mockTasks, mockTaskTypes,
  mockExecuteSQL, mockSchema,
  mockAlerts, mockAlertStats, mockAlertHistory,
  mockLogs, mockUsers, mockDatabasesList,
  mockStatus, mockDbConfigs, mockAddDbConfig, mockUpdateDbConfig, mockDeleteDbConfig, mockTestConnection,
} from './data'

// 是否为演示模式（由 Vite 编译时注入）
export const IS_DEMO = import.meta.env.VITE_DEMO_MODE === 'true' ||
  typeof window !== 'undefined' && window.location.hostname.endsWith('github.io')

/**
 * 判断是否为 mock 请求
 */
export function shouldMock(path: string): boolean {
  if (!IS_DEMO) return false
  // 始终 mock 所有 /api/ 请求
  return path.startsWith('/api/')
}

type RouteMatcher = {
  /** 用于匹配的测试函数 */
  match: (path: string, method: string) => boolean
  /** 处理函数，接收 (url, method, db, params) 返回 mock 数据 */
  handler: (url: URL, method: string, db: string, params: Record<string, unknown>) => Promise<any> | any
}

/**
 * 路由表：按注册顺序匹配，越精确的规则越靠前
 */
const ROUTE_TABLE: RouteMatcher[] = [
  // ── 精确路径 ──
  { match: (p) => p === '/api/status', handler: () => mockStatus() },
  { match: (p) => p === '/api/security', handler: () => mockSecurity() },
  { match: (p) => p === '/api/backups', handler: () => mockBackups() },
  { match: (p) => p === '/api/databases', handler: () => mockDatabasesList() },
  { match: (p) => p === '/api/alerts', handler: () => mockAlerts() },

  // ── 健康检查（前缀匹配，注意 all 先于 /health 单例） ──
  { match: (p) => p.startsWith('/api/health/all'), handler: () => mockAllHealth() },
  { match: (p, m, db) => p.startsWith('/api/health'), handler: (u, _m, db) => mockHealth(db) },

  // ── 慢查询 ──
  { match: (p) => p.startsWith('/api/slow-queries'), handler: (u) => mockSlowQueries(Number(u.searchParams.get('top')) || 10, Number(u.searchParams.get('hours')) || 1) },

  // ── 诊断 ──
  { match: (p) => p.startsWith('/api/diagnose/realtime'), handler: (u, _m, db) => mockRealtimeDiagnose(db) },
  { match: (p) => p.startsWith('/api/diagnose/top'), handler: (u) => mockTopSql(Number(u.searchParams.get('limit')) || 10) },
  { match: (p) => p.startsWith('/api/diagnose/locks'), handler: () => mockLocks() },
  { match: (p) => p.startsWith('/api/diagnose/connection'), handler: () => mockTestConnection() },
  { match: (p) => p.startsWith('/api/diagnose/space'), handler: (u) => mockSpace(Number(u.searchParams.get('top')) || 20) },
  { match: (p) => p.startsWith('/api/diagnose/connections'), handler: () => mockConnections() },

  // ── 巡检 ──
  { match: (p) => p.startsWith('/api/inspector/report'), handler: () => mockInspectorReport() },

  // ── 监控 ──
  { match: (p) => p.startsWith('/api/monitor/anomalies'), handler: (u) => mockAnomalies(Number(u.searchParams.get('hours')) || 6) },
  { match: (p) => p.startsWith('/api/monitor/capacity'), handler: (u) => mockCapacity(u.searchParams.get('resource') || 'disk') },
  { match: (p) => p.startsWith('/api/monitor/trends'), handler: () => mockTrends() },

  // ── 备份 ──
  { match: (p, m) => p.startsWith('/api/backup') && m === 'POST', handler: () => mockCreateBackup() },

  // ── 任务调度（精确匹配优先于前缀） ──
  { match: (p) => p.endsWith('/tasks/types'), handler: () => mockTaskTypes() },
  { match: (p) => !!p.match(/\/api\/tasks\/\d+\/toggle/), handler: () => ({ success: true, is_enabled: true, message: '任务状态已切换（演示模式）' }) },
  { match: (p, m) => p.startsWith('/api/tasks') && m === 'POST', handler: () => ({ success: true, id: Date.now(), message: '任务已创建（演示模式）' }) },
  { match: (p, m) => p.startsWith('/api/tasks') && m === 'DELETE', handler: (u) => ({ success: true, message: '任务已删除（演示模式）' }) },
  { match: (p) => p.startsWith('/api/tasks'), handler: () => mockTasks() },

  // ── 日志 ──
  { match: (p) => p.startsWith('/api/logs'), handler: (u) => mockLogs(Number(u.searchParams.get('hours')) || 24) },

  // ── 数据库配置（精确方法匹配优先于正则） ──
  { match: (p, m) => p.startsWith('/api/config/databases/test'), handler: () => mockTestConnection() },
  { match: (p, m) => p.startsWith('/api/config/databases') && m === 'GET', handler: () => mockDbConfigs() },
  { match: (p, m) => p.startsWith('/api/config/databases') && m === 'POST', handler: (u, _m, _db, params) => mockAddDbConfig(params) },
  { match: (p, m) => !!p.match(/\/api\/config\/databases\/\w+/) && m === 'PUT', handler: (u) => mockUpdateDbConfig(u.pathname.split('/').pop() || '', {}) },
  { match: (p, m) => !!p.match(/\/api\/config\/databases\/\w+/) && m === 'DELETE', handler: (u) => mockDeleteDbConfig(u.pathname.split('/').pop() || '') },

  // ── SQL 执行 ──
  { match: (p, m) => p.startsWith('/api/sql/execute') && m === 'POST', handler: (u) => mockExecuteSQL(u.searchParams.get('sql') || 'select 1') },
  { match: (p) => p.startsWith('/api/sql/schema'), handler: (u) => mockSchema(u.searchParams.get('table') || undefined) },

  // ── 告警 ──
  { match: (p) => p.startsWith('/api/alerts/stats'), handler: () => mockAlertStats() },
  { match: (p) => p.startsWith('/api/alerts/history'), handler: (u) => mockAlertHistory(Number(u.searchParams.get('hours')) || 24) },
  { match: (p) => !!p.match(/\/api\/alerts\/\d+\/resolve/), handler: () => ({ success: true, message: '告警已解决（演示模式）' }) },
  { match: (p) => !!p.match(/\/api\/alerts\/\d+\/acknowledge/), handler: () => ({ success: true, message: '告警已确认（演示模式）' }) },
  { match: (p) => p.startsWith('/api/alerts/resolve-all'), handler: () => ({ success: true, resolved_count: 3 }) },
  { match: (p) => p.startsWith('/api/alerts'), handler: () => mockAlerts() },

  // ── 认证 ──
  { match: (p, m) => p.startsWith('/api/auth/users') && m === 'GET', handler: () => mockUsers() },
  { match: (p) => !!p.match(/\/api\/auth\/users\/\d+\/role/), handler: () => ({ success: true, message: '角色已更新（演示模式）' }) },
  { match: (p) => !!p.match(/\/api\/auth\/users\/\d+\/toggle/), handler: () => ({ success: true, is_active: true, message: '用户状态已切换（演示模式）' }) },
  { match: (p) => p.startsWith('/api/auth/me'), handler: () => ({ id: 1, username: 'demo', role: 'admin', email: 'demo@example.com', last_login: new Date().toISOString() }) },
  { match: (p, m) => p.startsWith('/api/auth/login') && m === 'POST', handler: () => ({ access_token: 'demo-token', token_type: 'bearer', username: 'demo', role: 'admin' }) },
  { match: (p) => p.startsWith('/api/auth/register'), handler: (u, _m, _db, params) => ({ access_token: 'demo-token', token_type: 'bearer', username: params.username, role: 'editor' }) },
  { match: (p) => p.startsWith('/api/auth/logout'), handler: () => ({ success: true, message: '已退出登录' }) },
]

/**
 * 根据路径和选项返回 mock 数据
 */
export async function handleMock(path: string, options?: RequestInit): Promise<any> {
  await mockDelay(80, 300)

  // 解析路径和方法
  const url = new URL(path, 'http://localhost')
  const method = options?.method || 'GET'
  const db = url.searchParams.get('database') || 'default'
  const params = options?.body ? JSON.parse(options.body.toString()) : {}

  // 路由表匹配
  for (const route of ROUTE_TABLE) {
    if (route.match(path, method, db)) {
      return route.handler(url, method, db, params)
    }
  }

  // 兜底
  return { success: true, message: '演示模式（模拟数据）' }
}