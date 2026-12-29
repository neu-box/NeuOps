<script setup>
/**
 * 任务队列列表。
 * - 行: 用户 · 排位 · 命令 · ETA · 操作（标注/重跑）
 *   · 位置列: ▶=运行中 数字=队列位置
 * - 勾选 → 批量删除
 * - 点击任意行 → 右侧显示基本信息（运行/已完成/失败另可看日志）
 * - markedTasks: 本地 ★ 标注（localStorage）
 */
import Icon from '../../../shared/ui/Icon.vue'
import { formatTimeShort, taskDeviceCount, statusLabel, etaText, idleWatchdogText, taskSummary } from '../../../shared/format'

const props = defineProps({
  tasks: { type: Array, default: () => [] },
  active: Object,
  myUsername: { type: String, default: '' },
  checked: { type: Array, default: () => [] },
  marked: { type: Array, default: () => [] },
  deleting: { type: Boolean, default: false },
})
const emit = defineEmits(['select-task', 'toggle-check', 'check-all', 'toggle-mark', 'rerun'])

// 所有行均可点击 → 右侧面板显示基本信息（排队任务无日志，只显示信息）
function onRowClick(task) {
  emit('select-task', task)
}

function stateText(task) {
  if (task.preempting) return '抢占中'
  if (task.preemptible) return '可抢占'
  if (task.status === 'queued' && task.preempt_count) return '抢占后重排'
  return statusLabel(task.status)
}
</script>

<template>
  <div>
    <div v-if="!tasks.length" class="queue-empty">
      <Icon name="inbox" :size="22" />
      <p class="mt-8">队列为空</p>
    </div>

    <div v-if="tasks.length" class="queue-row headings">
      <span></span><span>用户</span><span class="pos">排位</span><span>任务</span><span>卡数</span>
      <span class="extended">设备编号</span><span class="extended">提交时间</span><span>状态 / 预计等待</span><span></span>
    </div>
    <div v-for="task in tasks" :key="(task.node_id || 'n') + '/' + task.task_id"
         class="queue-row clickable"
         :class="{
           selected: checked.includes(task.task_id),
           viewing: active?.task_id === task.task_id && active?.node_id === task.node_id,
         }"
         @click="onRowClick(task)">
      <input type="checkbox" class="checkbox"
             :checked="checked.includes(task.task_id)"
             @click.stop
             @change="emit('toggle-check', task.task_id)">
      <span class="user" :class="{ me: task.user_id === myUsername }" :title="task.user_id">{{ task.user_id || '?' }}</span>
      <span class="pos">
        <template v-if="task.status === 'running'">▶</template>
        <template v-else>{{ task.position || '—' }}</template>
      </span>
      <span class="cmd" :title="task.command">{{ taskSummary(task) }}</span>
      <span>{{ taskDeviceCount(task) }}</span>
      <span class="extended ellipsis">{{ (task.devices?.length ? task.devices : task.device_ids || []).map(id => String(id).split(':').pop()).join(', ') || '—' }}</span>
      <span class="extended">{{ formatTimeShort(task.created_at) }}</span>
      <div class="queue-meta">
        <span class="badge"  :class="[task.status,{borrow:task.preemptible || task.preempting || (task.preempt_count && task.status === 'queued')}]"><span class="dot" />{{ stateText(task) }}</span>
        <span v-if="task.timeout_seconds > 0" class="text-3 small" title="设置了 timeout，可参与限时任务窗口优先调度">限时任务</span>
        <span v-if="task.status === 'queued' && task.eta != null" class="eta">{{ etaText(task.eta) }}</span>
        <span v-if="idleWatchdogText(task.idle_watchdog)" class="watchdog small"
              :class="{ 'text-danger': ['warning', 'terminating'].includes(task.idle_watchdog.phase) }"
              :title="idleWatchdogText(task.idle_watchdog)">{{ idleWatchdogText(task.idle_watchdog) }}</span>
      </div>
      <span class="actions">
        <button v-if="task.status === 'completed' || task.status === 'failed'"
                class="btn btn-ghost btn-icon"
                :class="{ always: marked.includes(task.task_id) }"
                :style="marked.includes(task.task_id) ? 'color:var(--warning)' : ''"
                :title="marked.includes(task.task_id) ? '取消标注' : '标注此任务'"
                @click.stop="emit('toggle-mark', task.task_id)">
          <Icon name="star" :size="13" />
        </button>
        <button v-if="task.status === 'completed' || task.status === 'failed'"
                class="btn btn-ghost btn-icon"
                :disabled="task.submission_kind === 'script' || task.mode === 'script'"
                :title="task.submission_kind === 'script' || task.mode === 'script' ? '脚本任务请重新上传文件' : '重新执行此命令'"
                @click.stop="emit('rerun', task)">
          <Icon name="play" :size="13" />
        </button>
      </span>
    </div>
  </div>
</template>

<style scoped>
.queue-row{display:grid;grid-template-columns:15px clamp(62px,16cqw,106px) 30px minmax(80px,1fr) 32px 104px 50px;gap:7px;padding:10px 12px;align-items:center;font-size:12px}
.queue-row .pos{width:auto;text-align:center}
.headings .pos{font:inherit;color:inherit}
.queue-row.viewing{background:var(--accent-soft);box-shadow:inset 3px 0 var(--accent)}
.queue-row.headings{position:sticky;top:0;z-index:2;background:var(--surface-2);color:var(--text-2);font-size:12px}
.queue-row .cmd{display:block;font-size:13px;color:var(--text)}
.queue-row .user{width:auto;font-size:12px;font-weight:400}
.watchdog{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:100%}
.queue-meta{display:flex;flex-direction:column;align-items:flex-start;gap:3px;min-width:0}
.queue-row .actions{gap:0}
.actions .btn{width:24px}
.extended{display:none;color:var(--text-2)}
.borrow{background:var(--accent-soft);color:var(--accent)}
@container (min-width: 840px) {
  .queue-row{grid-template-columns:16px clamp(100px,12cqw,150px) 34px minmax(115px,1fr) 50px 88px 105px 160px 54px;padding:9px 16px}
  .extended{display:block}
  .queue-meta{flex-flow:row wrap;align-items:center;gap:6px}
}
@container (max-width: 470px) {
  .queue-row{min-width:340px;grid-template-columns:14px 58px 26px minmax(65px,1fr) 26px 86px 26px;padding:8px;gap:4px}
  .actions{flex-direction:column}
}
@media (hover:none){.queue-row .actions{opacity:1}}
</style>
