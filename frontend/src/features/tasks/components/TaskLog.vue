<script setup>
/**
 * 任务日志查看器：元数据 + 全量拉取（带进度）+ 导出。
 * 排队中的任务无日志：只显示基本信息（位置/优先级/预计等待）。
 */
import { computed, onBeforeUnmount, onMounted, ref, toRef, watch } from 'vue'
import Icon from '../../../shared/ui/Icon.vue'
import { getTaskLogText } from '../api'
import { toast } from '../../../shared/store'
import { handleCR, statusLabel, formatTime, durationText, downloadText, estimatedRuntimeText, taskDeviceCount, etaText, idleWatchdogText, truncateCommand } from '../../../shared/format'
import { setPolling } from '../../../shared/composables/polling'
import { useTaskTiming } from '../timing'

const props = defineProps({
  task: { type: Object, default: null },  // 任务元数据
  nodeId: { type: String, default: '' },
})
const emit = defineEmits(['close'])

const state = ref('idle')  // idle | loading | done | error
const logText = ref('')
const errorMsg = ref('')
const progress = ref({ loaded: 0, total: 0 })
const logBody = ref(null)
const autoRefresh = ref(false)
const loading = ref(false)
const showFullCommand = ref(false)
const { startedAt, finishedAt, queueDuration, runtimeDuration } = useTaskTiming(toRef(props, 'task'))
watch(() => props.task?.command, () => { showFullCommand.value = false })
let reloadSeq = 0
let activeRequest = null
let stopPolling = null

function cancelLoad() {
  ++reloadSeq
  activeRequest?.abort()
  activeRequest = null
  loading.value = false
}

// 日志加载完成后滚动到末尾（最新输出）
function scrollLogToEnd() {
  requestAnimationFrame(() => {
    if (logBody.value) logBody.value.scrollTop = logBody.value.scrollHeight
  })
}

async function load() {
  if (loading.value) return
  if (!props.task || !props.nodeId) {
    state.value = 'idle'
    return
  }
  // 排队任务还没产生日志 → 不发起请求，面板只展示基本信息
  if (props.task.status === 'queued') {
    state.value = 'done'
    logText.value = ''
    errorMsg.value = ''
    return
  }
  const seq = ++reloadSeq
  const controller = new AbortController()
  activeRequest = controller
  loading.value = true
  state.value = 'loading'
  errorMsg.value = ''
  try {
    const text = await getTaskLogText(
      props.task.task_id,
      props.nodeId,
      (p) => { if (seq === reloadSeq) progress.value = p },
      controller.signal,
    )
    if (seq !== reloadSeq) return
    logText.value = handleCR(text)
    state.value = 'done'
    scrollLogToEnd()
  } catch (e) {
    if (seq !== reloadSeq || e.name === 'AbortError') return
    errorMsg.value = e.message
    state.value = 'error'
  } finally {
    if (seq === reloadSeq) {
      activeRequest = null
      loading.value = false
    }
  }
}

// Queue snapshots replace the task object periodically. Only a different
// task/node should trigger an initial load; status updates require opt-in.
watch([() => props.task?.task_id, () => props.nodeId], () => {
  autoRefresh.value = false
  cancelLoad()
  logText.value = ''
  progress.value = { loaded: 0, total: 0 }
  load()
}, { immediate: true })
watch(() => props.task?.status, () => {
  if (autoRefresh.value) load()
})
watch(autoRefresh, (enabled) => {
  if (!enabled && loading.value) {
    cancelLoad()
    state.value = props.task ? 'done' : 'idle'
  }
}, { flush: 'sync' })
onMounted(() => {
  stopPolling = setPolling(() => {
    if (autoRefresh.value && ['queued', 'running'].includes(props.task?.status)) return load()
  }, 5000)
})
onBeforeUnmount(() => { stopPolling?.(); cancelLoad() })

const progressPct = computed(() => {
  const { loaded, total } = progress.value
  if (!total) return 6
  return Math.max(6, Math.round(loaded / total * 100))
})
const progressText = computed(() => {
  const { loaded, total } = progress.value
  if (!total) return '加载中…'
  return `${Math.round(loaded / total * 100)}%   ${(loaded / 1024).toFixed(0)} / ${(total / 1024).toFixed(0)} KB`
})

const isQueued = computed(() => !!props.task && props.task.status === 'queued')

function exportLog() {
  if (!logText.value) return
  const ts = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
  downloadText(`${props.task.task_id}_${ts}.log`, logText.value)
  toast('日志已导出', 'success')
}

// 全宽独立日志页（新标签页打开，可自由缩放/搜索，不影响任务页）
function openInNewPage() {
  if (!props.task || !props.nodeId) return
  window.open(
    `/tasks/${encodeURIComponent(props.nodeId)}/${encodeURIComponent(props.task.task_id)}/log`,
    '_blank', 'noopener'
  )
}

defineExpose({ reload: load })
function formatTimeout(seconds) {
  if (seconds >= 3600 && seconds % 3600 === 0) return `${seconds / 3600} 小时`
  if (seconds >= 60 && seconds % 60 === 0) return `${seconds / 60} 分钟`
  return `${seconds} 秒`
}

</script>

<template>
  <div class="log-panel card">
    <div class="card-head task-log-head">
      <Icon name="terminal" :size="14" />
      <span class="card-title">{{ isQueued ? '任务信息' : '任务日志' }}</span>
      <span v-if="task" class="card-sub mono">{{ task.task_id }}</span>
      <span class="grow" />
      <label v-if="task" class="text-3 small" style="cursor:pointer">
        <input type="checkbox" v-model="autoRefresh" style="vertical-align:-2px">
        自动刷新 (5s)
      </label>
      <button v-if="task && !isQueued" class="btn btn-ghost btn-icon" title="新页面打开（全宽查看）" @click="openInNewPage">
        <Icon name="external" :size="14" />
      </button>
      <button v-if="task" class="btn btn-ghost btn-icon" title="重新加载" :disabled="loading" @click="load">
        <Icon name="refresh" :size="14" />
      </button>
      <button class="btn btn-ghost btn-icon" title="关闭" @click="emit('close')">
        <Icon name="close" :size="14" />
      </button>
    </div>

    <div v-if="!task" class="empty-state">
      <div class="icon">📋</div>
      <p>点击队列中的任务查看信息 / 日志</p>
      <p class="small">普通用户仅可查看自己任务的信息与日志</p>
    </div>

    <template v-else>
      <div class="log-meta">
        <span class="k">用户</span><span class="v">{{ task.user_id }}</span>
        <span class="k">命令</span>
        <span class="v command-meta">
          <span :title="task.command">{{ truncateCommand(task.command, 140) }}</span>
          <button v-if="task.command && truncateCommand(task.command, 140) !== task.command" class="btn btn-ghost btn-sm"
                  @click="showFullCommand = !showFullCommand">{{ showFullCommand ? '收起' : '查看完整命令' }}</button>
          <pre v-if="showFullCommand" class="full-command">{{ task.command }}</pre>
        </span>
        <span class="k">资源</span>
        <span class="v">
          CPU={{ task.cpu || 0 }}  内存={{ task.mem || 0 }}  设备={{ taskDeviceCount(task) }}
          <template v-if="task.devices && task.devices.length">（{{ task.devices.join(', ') }}）</template>
        </span>
        <span class="k">创建</span><span class="v">{{ formatTime(task.created_at) }}</span>
        <span class="k">预估耗时</span><span class="v">{{ estimatedRuntimeText(task.est_time) }}</span>
        <span class="k">开始时间</span><span class="v">{{ formatTime(startedAt) }}</span>
        <span class="k">结束时间</span><span class="v">{{ formatTime(finishedAt) }}</span>
        <span class="k">排队时长</span><span class="v">{{ queueDuration == null ? '—' : durationText(queueDuration) }}</span>
        <span class="k">实际运行时长</span><span class="v">{{ runtimeDuration == null ? '—' : durationText(runtimeDuration) }}</span>
        <span class="k">执行超时</span><span class="v">{{ task.timeout_seconds ? formatTimeout(task.timeout_seconds) : '不限' }}</span>
        <template v-if="task.effective_timeout_seconds && task.effective_timeout_seconds !== task.timeout_seconds">
          <span class="k">节点生效上限</span><span class="v">{{ formatTimeout(task.effective_timeout_seconds) }}</span>
        </template>
        <template v-if="idleWatchdogText(task.idle_watchdog)">
          <span class="k">持续空闲</span>
          <span class="v" :class="{ 'text-danger': ['warning', 'terminating'].includes(task.idle_watchdog.phase) }">
            {{ idleWatchdogText(task.idle_watchdog) }}
          </span>
        </template>
        <template v-if="isQueued">
          <span class="k">队列位置</span><span class="v">#{{ task.position ?? '?' }}</span>
          <span class="k">优先级</span><span class="v">{{ task.priority ? '赶论文' : '普通' }}</span>
          <span class="k">预计等待</span><span class="v">{{ etaText(task.eta) || '—' }}</span>
        </template>
        <span class="k">状态</span>
        <span class="v">
          {{ statusLabel(task.status) }}
          <template v-if="task.result">
            · 返回码 {{ task.result.returncode }}
            <span v-if="task.result.timed_out" class="text-danger">（超时）</span>
          </template>
        </span>
      </div>

      <div v-if="state === 'loading'" class="log-progress">
        <i :style="{ width: progressPct + '%' }"></i>
        <span>{{ progressText }}</span>
      </div>

      <div v-else-if="state === 'error'" class="empty-state">
        <div class="icon text-danger">⚠</div>
        <p class="mt-8 text-danger">{{ errorMsg }}</p>
      </div>

      <div v-else-if="isQueued" class="empty-state">
        <div class="icon">⏳</div>
        <p>任务在排队中</p>
        <p class="small">开始后此处显示日志，可点「重新加载」刷新</p>
      </div>

      <div v-else ref="logBody" class="log-body">{{ logText || '(无输出)' }}</div>

      <div v-if="state === 'done' && !isQueued" class="log-toolbar">
        <span class="text-3 small grow">{{ logText.length.toLocaleString() }} 字符</span>
        <button v-if="task" class="btn btn-sm" title="在全宽新页面中查看日志"
                @click="openInNewPage()">
          <Icon name="external" :size="13" /> 新页面
        </button>
        <button class="btn btn-sm" @click="exportLog">
          <Icon name="download" :size="13" /> 导出
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.task-log-head { flex-wrap: wrap; gap: 6px; }
.task-log-head > .card-sub { min-width: 0; max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.task-log-head label { white-space: nowrap; }
.task-log-head button { flex-shrink: 0; }
.command-meta { min-width: 0; }
.full-command { max-height: 180px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; margin: 6px 0 0; }
</style>
