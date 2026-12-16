import assert from 'node:assert/strict'
import { shareText, usageCost, usageShare, usageTime } from '../src/features/llm/usage.js'
import {
  formatTime, formatTimeShort,
  deviceMemoryLabel, deviceUtilizationLabel, deviceTelemetryState,
  deviceProcessSummary, deviceReservationSummary, deviceProcessLabel,
  idleWatchdogText,
} from '../src/shared/format.js'

process.env.TZ = 'UTC'
const iso = '2026-12-10T11:57:44Z'
const milliseconds = Date.parse(iso)
for (const input of [iso, '2026-12-10T19:57:44+08:00', milliseconds / 1000,
  String(milliseconds / 1000), milliseconds, String(milliseconds)]) {
  assert.equal(formatTime(input), '2026-12-10 11:57:44')
  assert.equal(formatTimeShort(input), '12-10 11:57')
}
for (const input of [null, undefined, '', '  ', NaN, Infinity, 'bad date', {}, true]) {
  assert.equal(formatTime(input), '—')
  assert.equal(formatTimeShort(input), '—')
}
assert.equal(formatTime(0), '1970-01-01 00:00:00')
console.log('Date formatting: timestamp/ISO/timezone/invalid-input checks passed')

assert.equal(usageTime('2026-12-15T16:00:00Z'), '2026-12-16 00:00:00')
assert.equal(usageTime(null), '—')
assert.equal(usageCost(0), '$0.00')
assert.equal(usageCost(0.00012), '$0.00012')
assert.equal(usageCost(null), '—')
assert.equal(shareText(usageShare(1, 8)), '12.5%')
assert.equal(shareText(usageShare(0, 8)), '0%')
assert.equal(shareText(usageShare(1, 100000)), '<0.01%')
for (const [mine, pool] of [[0, 0], [null, 30], [1, undefined], [9, 8]]) {
  assert.equal(shareText(usageShare(mine, pool)), '—')
}

// ── 设备遥测展示：null 必须是"未知"，不能显示 0 ─────────────
assert.equal(deviceMemoryLabel({}), '显存未知')
assert.equal(
  deviceMemoryLabel({
    memory_used_mb: 1024, memory_total_mb: 24576, memory_used_percent: 4.2,
  }),
  '1.0 GB / 24.0 GB（4.2%）',
)
assert.equal(
  deviceMemoryLabel({
    memory_used_mb: 100, memory_total_mb: 200, memory_used_percent: null,
  }),
  '100 MB / 200 MB（占比未知）',
)
assert.equal(deviceUtilizationLabel({}), '利用率未知')
assert.equal(deviceUtilizationLabel({ utilization_percent: 0 }), '利用率 0.0%')
assert.equal(deviceTelemetryState({ scheduler_free: true }), '可分配')
assert.equal(deviceTelemetryState({ scheduler_free: false }), '占用中')
assert.equal(deviceTelemetryState({}), '状态未知')
assert.equal(
  deviceTelemetryState({ scheduler_free: false, reservations: [{ owner: 'a' }] }),
  '已预留',
)
assert.equal(deviceProcessSummary({ processes_known: false }), '用户未知')
assert.equal(deviceProcessSummary({ processes_known: true, processes: [] }), '无可见进程')
assert.equal(
  deviceProcessSummary({
    processes_known: true,
    processes_coverage: 'compute',
    processes: [],
  }),
  '无可见计算进程',
)
assert.equal(
  deviceProcessSummary({
    processes_known: true,
    processes_coverage: 'compute',
    processes: [
      { pid: 1, user: 'alice' },
      { pid: 2, uid: 1001 },
      { pid: 3 },
      { pid: 4, user: 'bob' },
    ],
  }),
  'alice（pid 1），uid 1001（pid 2），pid 3 等 4 个（仅计算进程）',
)
assert.equal(
  deviceReservationSummary({
    reservations: [
      { owner: 'alice', kind: 'task' },
      { owner: 'bob', kind: 'session' },
    ],
  }),
  'alice（任务），bob（终端）',
)

assert.equal(
  deviceProcessLabel({
    pid: 9, user: 'alice', name: 'python', memory_mb: 512, alive: true,
  }),
  'alice（pid 9） · python · 显存 512 MB',
)
assert.equal(deviceProcessLabel({ pid: 10, alive: false }), 'pid 10 · 已退出')


// ── 持卡任务持续空闲倒计时；旧 Worker 没有字段时保持兼容 ─────────
assert.equal(idleWatchdogText(undefined), '')
assert.equal(idleWatchdogText(null), '')
assert.equal(idleWatchdogText({}), '')
assert.equal(idleWatchdogText({ phase: 'warmup' }), '')
assert.equal(idleWatchdogText({ phase: 'active' }), '')
assert.equal(
  idleWatchdogText({
    phase: 'idle', observed_idle_seconds: 65, remaining_seconds: 1735,
  }),
  '空闲 1m5s',
)
assert.equal(
  idleWatchdogText({
    phase: 'warning', observed_idle_seconds: 1504, remaining_seconds: 296,
  }),
  '⚠ 已空闲 25m4s，4m56s后回收',
)
assert.equal(
  idleWatchdogText({ phase: 'terminating' }), '持续空闲回收中')
console.log('Idle watchdog text: phases/legacy compatibility checks passed')
assert.equal(
  idleWatchdogText({ phase: 'warning', observed_idle_seconds: null, remaining_seconds: null }),
  '⚠ 空闲时长未知，回收时间未知',
)
