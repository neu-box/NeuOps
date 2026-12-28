<script setup>
/**
 * 任务日志独立页（全宽）：/tasks/:nodeId/:taskId/log
 *
 * 从任务页「新页面打开」进入：全宽查看长日志，支持复制/导出，
 * 初次进入只加载一次；勾选后每 5s 自动刷新，离开后不保留选项。
 * 权限与内嵌日志一致：仅任务属主/管理员（服务端校验）。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '../../../shared/ui/Icon.vue'
import { getTask, getTaskLogText } from '../api'
import { getAllNodes } from '../../nodes/api'
import { toast } from '../../../shared/store'
import { handleCR, statusLabel, formatTime, durationText, downloadText, estimatedRuntimeText, taskDeviceCount, truncateCommand } from '../../../shared/format'
import { setPolling } from '../../../shared/composables/polling'
import { useTaskTiming } from '../timing'

const route = useRoute()
const router = useRouter()
const nodeId = computed(() => route.params.nodeId)
const taskId = computed(() => route.params.taskId)

const task = ref(null)
const { startedAt, finishedAt, queueDuration, runtimeDuration } = useTaskTiming(task)
const nodeName = ref('')
const logText = ref('')
const state = ref('loading')       // loading | done | error
const errorMsg = ref('')
const progress = ref({ loaded: 0, total: 0 })
const autoRefresh = ref(false)
const loadingLog = ref(false)
const logBody = ref(null)
let seq = 0
let stopPolling = null
let activeRequest = null
let entrySeq = 0

function cancelLog() {
  ++seq
  activeRequest?.abort()
  activeRequest = null
  loadingLog.value = false
}

// 滚动跟随：首次加载滚到末尾；之后仅在用户已在底部时才跟随，
// 翻看历史日志时不被自动刷新拽下去
function nearBottom() {
  const el = logBody.value
  return !el || el.scrollHeight - el.scrollTop - el.clientHeight < 48
}
function scrollToEnd() {
  requestAnimationFrame(() => {
    const el = logBody.value
    if (el) el.scrollTop = el.scrollHeight
  })
}

async function loadMeta(entry) {
  try {
    const d = await getAllNodes()
    if (entry === entrySeq) {
      nodeName.value = (d.nodes || []).find(n => n.node_id === nodeId.value)?.name || nodeId.value
    }
  } catch { /* 节点名拿不到不影响看日志 */ }
  if (entry === entrySeq) await loadTask(entry)
}

async function loadTask(entry = entrySeq) {
  try {
    const data = await getTask(taskId.value, nodeId.value)
    if (entry === entrySeq) task.value = data
  } catch {
    if (entry === entrySeq) task.value = null   // 任务可能已被 worker 清理，日志接口仍可能可读
  }
}

async function loadLog() {
  if (loadingLog.value) return
  const s = ++seq
  const controller = new AbortController()
  activeRequest = controller
  loadingLog.value = true
  if (state.value !== 'done') state.value = 'loading'
  errorMsg.value = ''
  try {
    const text = await getTaskLogText(
      taskId.value,
      nodeId.value,
      (p) => { if (s === seq) progress.value = p },
      controller.signal,
    )
    if (s !== seq) return
    const follow = nearBottom()  // 首次加载时 logBody 尚未渲染 → true
    logText.value = handleCR(text)
    state.value = 'done'
    if (follow) scrollToEnd()
  } catch (e) {
    if (s !== seq || e.name === 'AbortError') return
    errorMsg.value = e.message
    state.value = 'error'
  } finally {
    if (s === seq) {
      activeRequest = null
      loadingLog.value = false
    }
  }
}

async function refresh(automatic = false) {
  const entry = entrySeq
  await loadTask(entry)
  if (automatic && !autoRefresh.value) return
  if (entry === entrySeq) await loadLog()
}
watch(autoRefresh, (enabled) => {
  if (!enabled && loadingLog.value) {
    cancelLog()
    state.value = 'done'
  }
}, { flush: 'sync' })

// Also reset when Vue Router reuses this component for another task.
watch([nodeId, taskId], async () => {
  const entry = ++entrySeq
  autoRefresh.value = false
  cancelLog()
  task.value = null
  nodeName.value = ''
  logText.value = ''
  errorMsg.value = ''
  progress.value = { loaded: 0, total: 0 }
  state.value = 'loading'
  await loadMeta(entry)
  if (entry !== entrySeq) return
  await loadLog()
}, { immediate: true })
onMounted(() => {
  stopPolling = setPolling(() => {
    if (autoRefresh.value && ['queued', 'running'].includes(task.value?.status)) return refresh(true)
  }, 5000)
})
onBeforeUnmount(() => {
  ++entrySeq
  stopPolling?.()
  cancelLog()
})

const isRunning = computed(() => task.value?.status === 'running')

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

async function copyLog() {
  if (!logText.value) return
  try {
    await navigator.clipboard.writeText(logText.value)
    toast('日志已复制到剪贴板', 'success')
  } catch {
    toast('复制失败（浏览器未授权剪贴板）', 'error')
  }
}

function exportLog() {
  if (!logText.value) return
  const ts = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
  downloadText(`${taskId.value}_${ts}.log`, logText.value)
  toast('日志已导出', 'success')
}
</script>

<template>
  <div>
    <div class="page-head">
      <div style="display:flex;align-items:center;gap:12px;min-width:0">
        <button class="btn" title="返回任务页" @click="router.push('/tasks')">
          <Icon name="chevron-right" :size="14" style="transform:rotate(180deg)" /> 任务
        </button>
        <div style="min-width:0">
          <h1 class="page-title mono" style="font-size:15px">
            任务日志 <span class="text-3">/</span> {{ taskId }}
          </h1>
          <div class="page-desc mono" style="word-break:break-all">
            <template v-if="task">
              <span class="text-3">[{{ nodeName }}]</span> <span :title="task.command">{{ truncateCommand(task.command, 160) }}</span>
            </template>
            <template v-else>命令未知（任务可能已被节点清理）</template>
          </div>
        </div>
      </div>
      <div class="page-actions">
        <span v-if="task" class="badge" :class="task.status">
          <span class="dot" />{{ statusLabel(task.status) }}
        </span>
        <label class="text-3 small" style="cursor:pointer">
          <input type="checkbox" v-model="autoRefresh" style="vertical-align:-2px">
          自动刷新 (5s)
        </label>
        <button class="btn" :disabled="loadingLog" @click="refresh()">
          <Icon name="refresh" :size="14" :class="{ spin: loadingLog }" /> 刷新
        </button>
        <button class="btn" :disabled="!logText" @click="copyLog">
          <Icon name="terminal" :size="14" /> 复制
        </button>
        <button class="btn" :disabled="!logText" @click="exportLog">
          <Icon name="download" :size="14" /> 导出
        </button>
      </div>
    </div>

    <div class="card log-page-card">
      <div v-if="task" class="log-meta">
        <span class="k">用户</span><span class="v">{{ task.user_id }}</span>
        <span class="k">节点</span><span class="v">{{ nodeName }}</span>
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
        <span class="k">状态</span>
        <span class="v">
          {{ statusLabel(task.status) }}
          <template v-if="task.result">
            · 返回码 {{ task.result.returncode }}
            <span v-if="task.result.timed_out" class="text-danger">（超时）</span>
          </template>
        </span>
      </div>

      <div v-if="state === 'loading' && !logText" class="log-progress">
        <i :style="{ width: progressPct + '%' }"></i>
        <span>{{ progressText }}</span>
      </div>

      <div v-else-if="state === 'error'" class="empty-state">
        <div class="icon text-danger">⚠</div>
        <p class="mt-8 text-danger">{{ errorMsg }}</p>
        <p class="small text-3">仅任务本人或管理员可查看日志</p>
      </div>

      <div v-else ref="logBody" class="log-body">
        <pre>{{ logText || '(无输出)' }}</pre>
      </div>

      <div v-if="state === 'done'" class="log-toolbar">
        <span class="text-3 small grow">{{ logText.length.toLocaleString() }} 字符
          <template v-if="isRunning && autoRefresh"> · 运行中，每 5s 自动刷新</template>
        </span>
        <button class="btn btn-sm" :disabled="!logText" @click="copyLog">
          <Icon name="terminal" :size="13" /> 复制
        </button>
        <button class="btn btn-sm" :disabled="!logText" @click="exportLog">
          <Icon name="download" :size="13" /> 导出
        </button>
      </div>
    </div>
  </div>
</template>
