<script setup>
import { policies } from '../settings'
import { nodeDevices, telemetryNote, deviceStateClass } from '../devices'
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
  sandboxError: { type: String, default: '' },
  sandboxes: { type: Array, default: () => [] },
  myUsername: { type: String, default: '' },
  isAdmin: { type: Boolean, default: false },
})
const emit = defineEmits(['submit', 'sandboxes', 'release'])

function barClass(pct) {
  return pct > 90 ? 'crit' : pct > 75 ? 'high' : ''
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
  return props.isAdmin || (props.myUsername && s.owner === props.myUsername)
}

function askRelease(s) {
  if (!props.selectedId || !canRelease(s)) return
  if (!window.confirm(`确定销毁沙盒 ${s.name} 吗？\n将终止其中所有进程并释放 CPU/内存/卡。`)) return
  emit('release', { nodeId: props.selectedId, name: s.name })
}
</script>

<template>
  <div>
    <section v-for="node in nodes" :key="node.node_id" class="card">
      <div class="card-head">
        <span class="status-dot" :class="node.status === 'online' ? 'online' : 'offline'" />
        <h2 class="card-title">{{ node.name }}</h2>
        <span class="card-sub">{{ node.ip }}:{{ node.port }}</span>
        <span v-if="node.status === 'online'" class="badge neutral">{{ policies[node.settings?.policy]?.[0] || '策略未知' }}</span>
        <span class="spacer" />
        <button class="btn btn-sm" :disabled="node.status !== 'online'" @click="emit('submit', node.node_id)">
          <Icon name="plus" :size="14" /> 在此提交任务
        </button>
      </div>
      <div v-if="node.status !== 'online'" class="card-body warning">离线 · {{ node.status_error || '无法连接' }}</div>
      <template v-else>
        <div class="metrics">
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
              <span v-for="(busy, minor) in node.dev_status" :key="minor"
                    class="device-chip" :class="{ busy: busy !== 0 }">{{ minor }}</span>
            </div>
            <span class="r-val">{{ node.idle_devices }} / {{ node.total_devices }} 空闲</span>
          </div>
        </div>
        <div v-if="telemetryNote(node)" class="warning note">{{ telemetryNote(node) }}</div>
        <div v-if="nodeDevices(node).length" class="table-wrap">
          <table class="table">
            <thead>
              <tr>
                <th>卡号</th><th>NUMA</th><th>状态</th>
                <template v-if="node.device_telemetry">
                  <th>利用率</th><th>显存</th><th>用户与进程</th>
                </template>
              </tr>
            </thead>
            <tbody>
              <tr v-for="card in nodeDevices(node)" :key="card.minor">
                <td class="cell-main">卡 {{ card.minor }}</td>
                <td class="text-2">{{ card.numa_node != null && card.numa_node >= 0 ? 'NUMA ' + card.numa_node : '—' }}</td>
                <td>
                  <span :class="deviceStateClass(card)">{{ deviceTelemetryState(card) }}</span>
                  <div v-if="card.mapping_certain === false || card.identity_ambiguous" class="warning">卡号映射待确认</div>
                </td>
                <template v-if="node.device_telemetry">
                  <td class="text-2">{{ deviceUtilizationLabel(card) }}</td>
                  <td class="text-2">{{ deviceMemoryLabel(card) }}</td>
                  <td class="processes">
                    {{ deviceProcessSummary(card) }}
                    <details v-if="card.processes_known === true && Array.isArray(card.processes) && card.processes.length">
                      <summary>全部进程（{{ card.processes.length }}）</summary>
                      <div v-for="process in card.processes" :key="process.pid">{{ deviceProcessLabel(process) }}</div>
                    </details>
                    <div v-if="card.reservations?.length">预留 · {{ deviceReservationSummary(card) }}</div>
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="sandboxes">
          <button class="btn btn-ghost btn-sm" :aria-expanded="node.node_id === selectedId"
                  @click="emit('sandboxes', node.node_id)">
            {{ node.node_id === selectedId ? '▾' : '▸' }} 活跃沙盒（{{ node.active_sandboxes ?? '—' }}）
          </button>
          <template v-if="node.node_id === selectedId">
            <span v-if="sandboxError" class="small warning">{{ sandboxError }}</span>
            <span v-else-if="sandboxes == null" class="small text-3">正在加载…</span>
            <span v-else-if="!sandboxes.length" class="small text-3">暂无沙盒明细</span>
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
          </template>
        </div>
      </template>
    </section>
  </div>
</template>

<style scoped>
.card-head { flex-wrap: wrap; overflow-wrap: anywhere; }
.metrics { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 260px), 1fr)); padding: 14px 16px; gap: 14px 32px; }
.resource-row { margin: 0; }
.device-chip { width: auto; min-width: 18px; height: 18px; padding: 0 2px; font: 11px/16px var(--mono); text-align: center; color: var(--success); }
.device-chip.busy { color: var(--text-2); }
.resource-row .r-val { width: auto; }
.resource-row .r-val, .resource-row .r-label, .table td { font-size: 12px; }
.table td { white-space: nowrap; padding-block: 8px; }
.table .processes { white-space: normal; overflow-wrap: anywhere; min-width: 155px; max-width: 400px; }
.processes summary { cursor: pointer; color: var(--accent); }
.free, .protected-idle { color: var(--success); }
.busy, .protected-busy, .warning { color: var(--warning); }
.unknown { color: var(--text-3); }
.note { padding: 0 16px 12px; }
.sandboxes { padding: 6px; border-top: 1px solid var(--border); }
</style>
