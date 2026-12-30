<script setup>
/**
 * 任务日志查看器：元数据 + 全量拉取（带进度）+ 导出。
 * 排队中的任务无日志：只显示基本信息（位置/优先级/预计等待）。
 */
import { computed, onBeforeUnmount, onMounted, ref, toRef, watch } from 'vue'
import Icon from '../../../shared/ui/Icon.vue'
import { getTaskLogText } from '../api'
import { toast } from '../../../shared/store'
import { handleCR, statusLabel, formatTime, durationText, downloadText, estimatedRuntimeText, taskDeviceCount, etaText, idleWatchdogText, truncateCommand, taskSummary } from '../../../shared/format'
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
const details = ref(false)
const wrap = ref(true)
const follow = ref(true)
const fullscreen = ref(false)
const search = ref('')
const displayed = computed(() => search.value
  ? logText.value.split('\n').filter(line => line.toLowerCase().includes(search.value.toLowerCase())).join('\n')
  : logText.value)
let offset = 0
function trackScroll() {
  const el = logBody.value
  if (el && el.clientHeight > 0) follow.value = el.scrollHeight - el.clientHeight - el.scrollTop < 12
}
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
    if (follow.value && logBody.value) logBody.value.scrollTop = logBody.value.scrollHeight
  })
}

async function load(incremental = false) {
  if (loading.value) return
  if (!props.task || !props.nodeId) {
    state.value = 'idle'
    return
  }
  // 排队任务还没产生日志 → 不发起请求，面板只展示基本信息
  if (props.task.status === 'queued' && !props.task.preempt_count) {
    offset = 0
    state.value = 'done'
    logText.value = ''
    errorMsg.value = ''
    return
  }
  const seq = ++reloadSeq
  const controller = new AbortController()
  activeRequest = controller
  loading.value = true
  const start = incremental === true ? offset : 0
  if (!start) state.value = 'loading'
  errorMsg.value = ''
  try {
    const text = await getTaskLogText(
      props.task.task_id,
      props.nodeId,
      (p) => { if (seq === reloadSeq) progress.value = p },
      controller.signal, start,
    )
    if (seq !== reloadSeq) return
    // Keep byte offsets independent of terminal CR normalization.
    offset = text.includes('\uFFFD') ? 0 : start + new TextEncoder().encode(text).length
    if (!start) logText.value = handleCR(text)
    else if (text) {
      const end = logText.value.lastIndexOf('\n') + 1
      logText.value = logText.value.slice(0,end) + handleCR(logText.value.slice(end) + text)
    }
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
  details.value = false
  follow.value = true
  offset = 0
  search.value = ''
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
    if (autoRefresh.value && ['queued', 'running'].includes(props.task?.status)) return load(true)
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

const isQueued = computed(() => !!props.task && props.task.status === 'queued' && !props.task.preempt_count)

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
  <div class="log-panel card" :class="{ fullscreen }" @keydown.esc="fullscreen = false">
    <div v-if="task" class="log-title">
      <strong class="mono ellipsis" :title="task.command">{{ taskSummary(task) }}</strong>
      <span class="badge" :class="task.status">{{ statusLabel(task.status) }}</span>
      <span class="ellipsis">{{ task.user_id }}</span>
      <span>{{ taskDeviceCount(task) }} 卡</span>
      <span v-if="runtimeDuration != null">{{ durationText(runtimeDuration) }}</span>
    </div>
    <div class="card-head task-log-head">
      <Icon name="terminal" :size="14" />
      <div class="tabs">
        <button v-if="!isQueued" class="tab" :class="{active: !details}" @click="details=false; scrollLogToEnd()">任务日志</button>
        <button class="tab" :class="{active: details || isQueued}" @click="details=true">任务详情</button>
      </div>
      <span v-if="task" class="card-sub mono">{{ task.task_id }}</span>
      <span class="grow" />
      <label v-if="task" class="text-3 small" style="cursor:pointer">
        <input type="checkbox" v-model="autoRefresh" style="vertical-align:-2px">
        自动刷新 (5s)
      </label>
      <button class="btn btn-ghost btn-sm" @click="fullscreen = !fullscreen">{{ fullscreen ? '退出全屏' : '全屏' }}</button>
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
      <div v-show="details || isQueued" class="log-meta">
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

      <template v-if="!isQueued && !details">
      <div v-if="state === 'loading'" class="log-progress">
        <i :style="{ width: progressPct + '%' }"></i>
        <span>{{ progressText }}</span>
      </div>

      <div v-else-if="state === 'error'" class="empty-state">
        <div class="icon text-danger">⚠</div>
        <p class="mt-8 text-danger">{{ errorMsg }}</p>
      </div>

      <div v-else ref="logBody" class="log-body" :class="{ nowrap: !wrap }" @scroll="trackScroll">{{ displayed || (search ? '无匹配日志' : '(无输出)') }}</div>
      <div v-if="state === 'done'" class="log-toolbar">
        <input v-model="search" type="search" placeholder="筛选日志行" class="input grow" aria-label="筛选日志行">
        <label><input type="checkbox" v-model="wrap"> 自动换行</label>
        <label><input type="checkbox" v-model="follow" @change="scrollLogToEnd"> 跟随末尾</label>
        <button v-if="task" class="btn btn-sm" title="在全宽新页面中查看日志"
                @click="openInNewPage()">
          <Icon name="external" :size="13" /> 新页面
        </button>
        <button class="btn btn-sm" @click="exportLog">
          <Icon name="download" :size="13" /> 导出
        </button>
      </div>
      </template>
    </template>
  </div>
</template>

<style scoped>
.log-title { display:flex; align-items:center; gap:10px; padding:13px 16px 0; color:var(--text-2); font-size:12px; white-space:nowrap }
.log-title strong { color:var(--text); font-size:14px; min-width:0 }
.log-title .ellipsis { max-width:45%; min-width:0 }
.log-meta{overflow:auto;align-content:start;gap:12px;padding:18px}
.log-panel.fullscreen{position:fixed;inset:8px;height:auto;z-index:120;box-shadow:0 0 0 100vw var(--bg)}
.log-body{font-size:13px;line-height:1.75}
.log-body.nowrap{white-space:pre;word-break:normal}
.log-toolbar{flex-wrap:wrap;font-size:12px}
.log-toolbar .input{width:140px;min-width:90px;max-width:300px;padding:5px 8px;font-size:12px}
.task-log-head { padding:10px 14px; flex-wrap: wrap; gap: 6px; }
.task-log-head > .card-sub { min-width: 0; max-width: 140px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.task-log-head label { white-space: nowrap; }
.task-log-head button { flex-shrink: 0; }
.command-meta { min-width: 0; }
.full-command { max-height: 180px; overflow: auto; white-space: pre-wrap; overflow-wrap: anywhere; margin: 6px 0 0; }
</style>
