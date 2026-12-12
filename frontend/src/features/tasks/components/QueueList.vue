<script setup>
/**
 * 任务队列列表。
 * - 行: 位置/状态 · 用户 · 命令 · ETA · 操作（标注/重跑）
 *   · 位置列: ▶=运行中 数字=队列位置
 * - 勾选 → 批量删除
 * - 点击任意行 → 右侧显示基本信息（运行/已完成/失败另可看日志）
 * - markedTasks: 本地 ★ 标注（localStorage）
 */
import { computed } from 'vue'
import Icon from '../../../shared/ui/Icon.vue'
import { statusLabel, etaText, idleWatchdogText, truncateCommand } from '../../../shared/format'

const props = defineProps({
  tasks: { type: Array, default: () => [] },
  myUsername: { type: String, default: '' },
  checked: { type: Array, default: () => [] },
  marked: { type: Array, default: () => [] },
  // 聚合视图时显示节点列
  showNode: { type: Boolean, default: false },
  deleting: { type: Boolean, default: false },
})
const emit = defineEmits(['select-task', 'toggle-check', 'check-all', 'toggle-mark', 'rerun'])

// 所有行均可点击 → 右侧面板显示基本信息（排队任务无日志，只显示信息）
function onRowClick(task) {
  emit('select-task', task)
}

const checkedCount = computed(() => props.checked.length)
</script>

<template>
  <div>
    <div v-if="!tasks.length" class="queue-empty">
      <Icon name="inbox" :size="22" />
      <p class="mt-8">队列为空</p>
    </div>

    <div v-for="task in tasks" :key="(task.node_id || 'n') + '/' + task.task_id"
         class="queue-row clickable"
         :class="{
           selected: checked.includes(task.task_id),
         }"
         @click="onRowClick(task)">
      <input type="checkbox" class="checkbox"
             :checked="checked.includes(task.task_id)"
             @click.stop
             @change="emit('toggle-check', task.task_id)">
      <span class="pos">
        <template v-if="task.status === 'running'">▶</template>
        <template v-else>{{ task.position ?? '?' }}</template>
      </span>
      <div class="queue-content">
        <div class="queue-identity">
          <span class="user" :class="{ me: task.user_id === myUsername }" :title="task.user_id">{{ task.user_id || '?' }}</span>
          <span v-if="showNode" class="queue-node text-3 small" :title="task.node_name">{{ task.node_name }}</span>
        </div>
        <span class="cmd" :title="task.command">{{ truncateCommand(task.command) }}</span>
      </div>
      <div class="queue-meta">
        <span class="badge" :class="task.status"><span class="dot" />{{ statusLabel(task.status) }}</span>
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
.queue-row { display: grid; grid-template-columns: 16px 26px minmax(0, 1fr) minmax(60px, 130px) auto; gap: 8px; min-width: 0; }
.queue-row .pos { width: auto; }
.queue-content { min-width: 0; }
.queue-identity { display: flex; gap: 8px; align-items: center; min-width: 0; margin-bottom: 3px; }
.queue-identity .user { width: auto; max-width: 100%; flex: 0 1 auto; }
.queue-node { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.queue-content .cmd { display: block; }
.queue-meta { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; min-width: 0; }
.watchdog { max-width: 100%; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.queue-row .actions { gap: 0; }
@media (max-width: 700px) {
  .queue-row { grid-template-columns: 16px 22px minmax(0, 1fr) auto; }
  .queue-meta { grid-column: 3; flex-direction: row; flex-wrap: wrap; justify-content: flex-start; }
  .queue-row .actions { grid-column: 4; grid-row: 1 / 3; opacity: 1; }
}
@media (hover: none) { .queue-row .actions { opacity: 1; } }
</style>
