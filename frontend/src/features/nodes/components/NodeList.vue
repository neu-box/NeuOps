<script setup>
/**
 * 节点列表（左栏）：在线/离线、CPU/内存/设备占用。
 * 点击选中节点；每个节点展开卡明细后可直接勾选卡号。
 */
import { computed } from 'vue'
import Icon from '../../../shared/ui/Icon.vue'
import {
  formatBytes, formatCpu, formatTime,
  cpuUsedPercent, memUsedPercent,
  deviceMemoryLabel, deviceUtilizationLabel, deviceTelemetryState,
  deviceProcessSummary, deviceReservationSummary, deviceProcessLabel,
} from '../../../shared/format'

const props = defineProps({
  nodes: { type: Array, default: () => [] },
  selectedId: { type: String, default: null },
  deviceIds: { type: Array, default: () => [] },
  sandboxes: { type: Array, default: () => [] },
  myUsername: { type: String, default: '' },
  isAdmin: { type: Boolean, default: false },
})
const emit = defineEmits(['select', 'refresh', 'manage', 'update:deviceIds', 'release'])

const selected = computed(() =>
  props.nodes.find(n => n.node_id === props.selectedId) || null)

function barClass(pct) {
  return pct > 90 ? 'crit' : pct > 75 ? 'high' : ''
}

function nodeDevices(node) {
  const cards = new Map()
  for (const raw of Object.keys(node.dev_status || {})) {
    const minor = Number(raw)
    if (Number.isInteger(minor) && minor >= 0) {
      const busy = node.dev_status[raw]
      cards.set(minor, { minor, scheduler_free: busy === 0 ? true : busy === 1 ? false : null })
    }
  }
  for (const card of telemetryDevices(node)) {
    const minor = Number(card.minor)
    if (Number.isInteger(minor) && minor >= 0) cards.set(minor, { ...card, minor })
  }
  return [...cards.values()].sort((a, b) => a.minor - b.minor)
}

function canSelectDevice(node, card) {
  return node.status === 'online'
    && Object.hasOwn(node.dev_status || {}, String(card.minor))
    && card.mapping_certain !== false && !card.identity_ambiguous
}

function toggleDevice(node, id) {
  const card = nodeDevices(node).find(item => item.minor === id)
  if (!card || !canSelectDevice(node, card)) return
  const sameNode = node.node_id === props.selectedId
  const set = new Set(sameNode ? props.deviceIds : [])
  if (set.has(id)) set.delete(id)
  else set.add(id)
  if (!sameNode) emit('select', node.node_id)
  emit('update:deviceIds', [...set].sort((a, b) => a - b))
}

function sandboxKind(s) {
  const rest = (s.name || '').replace(/^sbx_[^_]+_/, '').replace(/\.slice$/, '')
  return rest.startsWith('task_') ? '任务' : '终端'
}

function sandboxDevs(s) {
  const devs = (s.devices || []).map(d => String(d).split(':')[1])
  return devs.length ? `卡 ${devs.join(', ')}` : '无设备'
}

function canRelease(s) {
  return props.isAdmin || s.owner === props.myUsername
}

function askRelease(s) {
  if (!selected.value) return
  if (!window.confirm(`确定销毁沙盒 ${s.name} 吗？\n将终止其中所有进程并释放 CPU/内存/卡。`)) return
  emit('release', { nodeId: selected.value.node_id, name: s.name })
}

// ── 设备遥测（旧 Worker 不返回 device_telemetry 时整块隐藏） ──
function telemetry(node) {
  const value = node?.device_telemetry
  return value && typeof value === 'object' ? value : null
}

function telemetryDevices(node) {
  const value = telemetry(node)
  if (!Array.isArray(value?.devices)) return []
  return [...value.devices].sort((a, b) => (a.minor ?? 0) - (b.minor ?? 0))
}

function telemetryNote(node) {
  const value = telemetry(node)
  if (!value) return ''
  if (value.available !== true) return '设备指标暂不可用'
  if (value.stale === true) {
    const age = Number(value.age_seconds)
    return Number.isFinite(age) ? `数据可能过期（${Math.round(age)} 秒前）` : '数据可能过期'
  }
  return ''
}

function deviceStateClass(card) {
  if (card?.protected === true) {
    if (card?.protected_idle === true) return 'protected-idle'
    if (card?.protected_idle === false) return 'protected-busy'
    return 'unknown'
  }
  if (card?.scheduler_free === true) return 'free'
  if (card?.scheduler_free === false) return 'busy'
  return 'unknown'
}
</script>

<template>
  <div>
    <div class="row mb-8">
      <span class="card-title">节点</span>
      <span v-if="nodes.length" class="card-sub">
        {{ nodes.filter(n => n.status === 'online').length }}/{{ nodes.length }} 在线
      </span>
      <span class="grow" />
      <button class="btn btn-ghost btn-icon" title="刷新节点状态" @click="emit('refresh')">
        刷新
      </button>
      <button class="btn btn-ghost btn-icon" title="管理节点" @click="emit('manage')">
        管理
      </button>
    </div>

    <div v-if="!nodes.length" class="queue-empty">暂无节点，请联系管理员配置</div>

    <div v-for="node in nodes" :key="node.node_id"
         class="node-card mb-8"
         :class="{
           selected: node.node_id === selectedId,
           offline: node.status !== 'online',
         }"
         @click="emit('select', node.node_id)">
      <div class="node-head">
        <span class="status-dot" :class="node.status === 'online' ? 'online' : 'offline'" />
        <span class="node-name">{{ node.name }}</span>
        <span class="node-addr">{{ node.ip }}:{{ node.port }}</span>
      </div>

      <template v-if="node.status === 'online'">
        <div class="resource-row">
          <span class="r-label">CPU</span>
          <div class="progress">
            <i :class="barClass(cpuUsedPercent(node.idle_cpu, node.total_cpu))"
               :style="{ width: cpuUsedPercent(node.idle_cpu, node.total_cpu) + '%' }" />
          </div>
          <span class="r-val">{{ formatCpu(node.idle_cpu, node.total_cpu) }}</span>
        </div>
        <div class="resource-row">
          <span class="r-label">内存</span>
          <div class="progress">
            <i :class="barClass(memUsedPercent(node.idle_mem, node.total_mem))"
               :style="{ width: memUsedPercent(node.idle_mem, node.total_mem) + '%' }" />
          </div>
          <span class="r-val">{{ formatBytes(node.total_mem - node.idle_mem) }} / {{ formatBytes(node.total_mem) }}</span>
        </div>
        <div class="resource-row">
          <span class="r-label">设备</span>
          <div class="device-chips grow">
            <span v-for="i in node.idle_devices" :key="'i' + i" class="device-chip" />
            <span v-for="i in (node.total_devices - node.idle_devices)" :key="'b' + i" class="device-chip busy" />
          </div>
          <span class="r-val">{{ node.idle_devices }} / {{ node.total_devices }} 空闲</span>
        </div>
        <details v-if="nodeDevices(node).length" class="device-dropdown" @click.stop>
          <summary>
            <span>卡明细 / 选卡（{{ nodeDevices(node).length }}）</span>
            <span v-if="node.node_id === selectedId && deviceIds.length" class="dt-selected">已选 {{ deviceIds.length }}</span>
          </summary>
          <div class="device-telemetry">
            <div v-if="telemetryNote(node)" class="dt-note">{{ telemetryNote(node) }}</div>
            <p class="dt-note selection-note">占用卡可勾选排队，实际分配以节点调度为准。</p>
            <div v-for="card in nodeDevices(node)" :key="'dt-' + node.node_id + '-' + card.minor"
                 class="dt-card" :class="{ checked: node.node_id === selectedId && deviceIds.includes(card.minor) }">
              <div class="dt-top">
                <label class="dt-select" :class="{ disabled: !canSelectDevice(node, card) }">
                  <input type="checkbox" :aria-label="`${node.name} 卡 ${card.minor}`"
                         :checked="node.node_id === selectedId && deviceIds.includes(card.minor)"
                         :disabled="!canSelectDevice(node, card)"
                         @change="toggleDevice(node, card.minor)">
                  <span class="dt-name">卡{{ card.minor }}<span v-if="card.numa_node != null" class="dt-numa"> · NUMA {{ card.numa_node }}</span></span>
                </label>
                <span class="dt-state" :class="deviceStateClass(card)">{{ deviceTelemetryState(card) }}</span>
              </div>
              <template v-if="telemetry(node)">
                <div class="dt-metrics">
                  <span class="dt-mem">{{ deviceMemoryLabel(card) }}</span>
                  <span class="dt-util">{{ deviceUtilizationLabel(card) }}</span>
                </div>
                <div class="dt-line"><span class="dt-key">使用</span>{{ deviceProcessSummary(card) }}</div>
                <details v-if="card.processes_known === true && Array.isArray(card.processes) && card.processes.length"
                         class="dt-processes">
                  <summary>全部进程（{{ card.processes.length }}）</summary>
                  <div v-for="process in card.processes" :key="'p-' + card.minor + '-' + process.pid" class="dt-process">
                    {{ deviceProcessLabel(process) }}
                  </div>
                </details>
                <div v-if="Array.isArray(card.reservations) && card.reservations.length" class="dt-line">
                  <span class="dt-key">预留</span>{{ deviceReservationSummary(card) }}
                </div>
              </template>
              <div v-if="card.mapping_certain === false || card.identity_ambiguous" class="dt-line dt-warn">
                卡号映射待确认，设备级归属以管理员核对为准
              </div>
            </div>
            <button v-if="node.node_id === selectedId && deviceIds.length" type="button"
                    class="btn btn-sm mt-8" @click="emit('update:deviceIds', [])">清空指定卡号</button>
          </div>
        </details>
      </template>
      <div v-else class="node-error ellipsis" :title="node.status_error">
        离线：{{ node.status_error || '无法连接' }}
      </div>
    </div>

    <!-- 选中节点：活跃沙盒 -->
    <div v-if="selected && sandboxes.length" class="card mt-12">
      <div class="card-head">
        <span class="card-title">活跃沙盒</span>
        <span class="card-sub">{{ sandboxes.length }}</span>
      </div>
      <div class="card-body flush">
        <div v-for="s in sandboxes" :key="s.name" class="row" style="padding:7px 14px;font-size:12px">
          <span class="badge neutral" style="font-size:10.5px;padding:0 7px">
            {{ sandboxKind(s) }}
          </span>
          <span class="grow ellipsis text-2">{{ s.owner || '?' }}</span>
          <span class="text-3">{{ sandboxDevs(s) }}</span>
          <span class="text-3" style="font-family:var(--mono);font-size:11px">
            {{ formatTime(s.created_at) }}
          </span>
          <button v-if="canRelease(s)" class="btn btn-ghost btn-icon"
                  style="width:22px;height:22px;flex:none" :title="`销毁沙盒（终止其中进程）`"
                  @click="askRelease(s)">
            <Icon name="trash" :size="12" />
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.node-card .node-head { flex-wrap: wrap; }
.node-card .node-addr { max-width: 100%; overflow-wrap: anywhere; }
.device-dropdown { margin-top: 10px; }
.device-dropdown > summary { cursor: pointer; font-size: 12px; color: var(--text-2); }
.dt-selected { margin-left: 8px; color: var(--accent); }
.dt-select { display: flex; align-items: center; gap: 6px; cursor: pointer; }
.dt-select.disabled { cursor: not-allowed; opacity: .65; }
.dt-select input { margin: 0; accent-color: var(--accent); }
.dt-card.checked { background: var(--accent-soft); border-radius: 6px; }
.dt-metrics { display: flex; flex-wrap: wrap; gap: 4px 8px; margin-top: 4px; font-size: 11px; }
.dt-metrics .dt-mem { margin-left: 0; }
.selection-note { color: var(--text-3); font-size: 11px; margin: 4px 0; }
.dt-state.protected-idle { color: var(--success); }
.dt-state.protected-busy { color: var(--warning); }
.dt-line, .dt-process { overflow-wrap: anywhere; }
.device-telemetry {
  margin-top: 7px;
  padding-top: 6px;
  border-top: 1px dashed var(--border);
}
.dt-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
  color: var(--text-3);
  margin-bottom: 3px;
}
.dt-note { color: var(--warning); }
.dt-card { padding: 4px 0; border-top: 1px solid var(--border); }
.dt-card:first-of-type { border-top: none; padding-top: 0; }
.dt-top {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 11px;
}
.dt-name { font-weight: 600; }
.dt-state {
  font-size: 10px;
  padding: 0 5px;
  border: 1px solid var(--border);
  border-radius: 6px;
  color: var(--text-3);
}
.dt-state.free { color: var(--success); }
.dt-state.busy { color: var(--warning); }
.dt-mem, .dt-util { font-family: var(--mono); color: var(--text-2); }
.dt-mem { margin-left: auto; }
.dt-line {
  margin-top: 2px;
  font-size: 11px;
  line-height: 1.4;
  color: var(--text-2);
}
.dt-key { color: var(--text-3); margin-right: 6px; }
.dt-warn { color: var(--warning); }
.dt-processes {
  margin-top: 3px;
  font-size: 11px;
  color: var(--text-2);
}
.dt-processes summary {
  cursor: pointer;
  color: var(--text-3);
  user-select: none;
}
.dt-process { padding: 2px 0 0 12px; }
</style>
