/** NodeList 设备明细的源级契约 + 纯格式化兜底（无需浏览器/DOM）。 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { nodeDevices, telemetryNote, canSelectDevice } from '../src/features/nodes/devices.js'
import {
  deviceMemoryLabel, deviceUtilizationLabel, deviceTelemetryState,
  deviceProcessSummary, deviceProcessLabel, deviceReservationSummary,
} from '../src/shared/format.js'

const source = readFileSync(
  new URL('../src/features/nodes/components/NodeList.vue', import.meta.url), 'utf8')

// 旧 Worker 只有 dev_status，额外指标隐藏。只有遥测的卡仍可查看。
assert.match(source, /v-if="node.device_telemetry"/)
const node = { status: 'online', dev_status: { 1: 1, 0: 0 } }
assert.deepEqual(nodeDevices(node), [{ minor: 0, scheduler_free: true }, { minor: 1, scheduler_free: false }])
assert.equal(telemetryNote(node), '')
node.device_telemetry = { available: false, devices: {} }
assert.equal(nodeDevices(node).length, 2)
assert.equal(telemetryNote(node), '设备指标暂不可用')
node.device_telemetry = { available: true, stale: true, age_seconds: 13, devices: [{ minor: 2 }] }
assert.match(telemetryNote(node), /数据可能过期.*13 秒/)
assert.equal(canSelectDevice(node, nodeDevices(node)[2]), false)

// 所有 PID/用户都能展开查看，不截断到前 3 个。
assert.match(source, /全部进程/)
assert.match(source, /v-for="process in card\.processes"/)
assert.match(source, /deviceProcessLabel\(process\)/)

// 未知/过期状态不能用绿色"可分配"或 0 掩盖。
assert.match(source, /deviceTelemetryState\(card\)/)
assert.match(source, /卡号映射待确认/)

// 纯函数兜底：null/缺失 -> 未知，0 是合法测量值。
assert.equal(deviceMemoryLabel(null), '显存未知')
assert.equal(deviceUtilizationLabel({}), '利用率未知')
assert.equal(deviceTelemetryState({ scheduler_free: null }), '状态未知')
assert.equal(deviceProcessSummary({ processes_known: false }), '用户未知')
assert.equal(
  deviceProcessLabel({ pid: 7, user: 'alice', name: 'python', alive: true }),
  'alice（pid 7） · python',
)
assert.equal(
  deviceReservationSummary({ reservations: [{ owner: 'bob', kind: 'task' }] }),
  'bob（任务）',
)
console.log('Device telemetry UI contract: fallback/details checks passed')
