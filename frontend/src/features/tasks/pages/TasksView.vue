<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import Icon from '../../../shared/ui/Icon.vue'
import Modal from '../../../shared/ui/Modal.vue'
import Drawer from '../../../shared/ui/Drawer.vue'
import NodeList from '../../nodes/components/NodeList.vue'
import QueueList from '../components/QueueList.vue'
import Stepper from '../../../shared/ui/Stepper.vue'
import TaskLog from '../components/TaskLog.vue'
import TaskTimeoutField from '../components/TaskTimeoutField.vue'
import { timeoutParams } from '../timeout'
import { submitCommand as postCommand, submitScript, listMainQueue, listMyQueue, deleteTasks } from '../api'
import { getAllNodes, listSandboxes as getSandboxes } from '../../nodes/api'
import { authRO, toast } from '../../../shared/store'
import { joinCommandLines, memToGB, statusLabel } from '../../../shared/format'
import { setPolling } from '../../../shared/composables/polling'

const user = computed(() => authRO.user)

// ── 节点 ────────────────────────────────────────────────────
const nodes = ref([])
const selectedNodeId = ref(null)
const resourcesOpen = ref(false)
const returnToSubmit = ref(false)
function adjustCards() {
  returnToSubmit.value = true
  submitOpen.value = false
  resourcesOpen.value = true
}
watch(resourcesOpen, open => {
  if (!open && returnToSubmit.value) {
    returnToSubmit.value = false
    submitOpen.value = true
  }
})
const nodesBusy = ref(false)
const sandboxes = ref([])
const deviceIds = ref([])

async function loadNodes(live = false) {
  nodesBusy.value = true
  try {
    const data = await getAllNodes(live)
    nodes.value = data.nodes || []
    const cur = nodes.value.find(n => n.node_id === selectedNodeId.value)
    // Node selection is deliberately never automatic: both command and
    // upload submission require the user to pick a node explicitly.
    if (!cur) {
      selectedNodeId.value = null
      deviceIds.value = []
    }
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    nodesBusy.value = false
  }
}

const selectedNode = computed(() =>
  nodes.value.find(n => n.node_id === selectedNodeId.value) || null)
// 默认只浏览第一台机器，新建任务仍需显式选择执行节点。
const queueNodeId = computed(() => selectedNodeId.value ?? nodes.value[0]?.node_id ?? null)
const nodeOnline = computed(() => selectedNode.value?.status === 'online')

function selectNode(nodeId) {
  if (selectedNodeId.value === nodeId) return
  selectedNodeId.value = nodeId
  deviceIds.value = []
  sandboxes.value = []
  loadSandboxes()
}

async function loadSandboxes() {
  if (!selectedNodeId.value) { sandboxes.value = []; return }
  const nodeId = selectedNodeId.value
  try {
    const data = await getSandboxes(nodeId)
    if (selectedNodeId.value === nodeId) sandboxes.value = data.sandboxes || []
  } catch {
    if (selectedNodeId.value === nodeId) sandboxes.value = []
  }
}

// 销毁左栏沙盒（复用 DELETE /tasks 的沙盒分流，服务端校验属主/admin）
async function releaseSandbox({ nodeId, name }) {
  try {
    const data = await deleteTasks({ node_id: nodeId, task_ids: [name] })
    toast(data?.message || `沙盒 ${name} 已销毁`, 'success')
    loadSandboxes()
  } catch (e) {
    toast(e.message, 'error')
  }
}

// ── 提交表单 ────────────────────────────────────────────────
const form = reactive({
  cpu: 20,
  memory: 20,
  memUnit: 'GB',
  deviceNum: 1,
  priority: 0,
  estTime: '',
  timeoutSeconds: '',
  command: '',
  targetType: 'host',
  container: '',
  containerWorkdir: '',
  containerUser: '',
  containerEnv: '',
})
const submitting = ref(false)
const submittingBatch = ref(false)
const submitOpen = ref(false)
const submitBusy = computed(() => submitting.value || submittingBatch.value)
function openSubmit() { submitOpen.value = true }
const submitMode = ref('command')          // command | script
const scriptFile = ref(null)
const scriptError = ref('')
const scriptInput = ref(null)
const MAX_SCRIPT_BYTES = 32 * 1024

const memMax = computed(() => form.memUnit === 'GB' ? 256 : 65536)

function buildTarget() {
  if (form.targetType !== 'docker_existing') return { type: 'host' }
  const container = form.container.trim()
  if (!container) throw new Error('请输入已有 Docker 容器名称或 ID')
  const env = {}
  for (const rawLine of form.containerEnv.split('\n')) {
    const line = rawLine.trim()
    if (!line) continue
    const i = line.indexOf('=')
    if (i <= 0) throw new Error(`环境变量格式错误: ${line}`)
    env[line.slice(0, i).trim()] = line.slice(i + 1)
  }
  return {
    type: 'docker_existing',
    container,
    workdir: form.containerWorkdir.trim(),
    user: form.containerUser.trim(),
    env,
  }
}

function buildResourceParams() {
  if (deviceIds.value.some(id => !Object.hasOwn(selectedNode.value?.dev_status || {}, String(id)))) {
    throw new Error('所选卡号已不在当前节点中，请重新选择')
  }
  const params = {
    cpu: form.cpu,
    memory: form.memory,
    mem_unit: form.memUnit,
    device_num: deviceIds.value.length > 0 ? 0 : form.deviceNum,
    device_ids: deviceIds.value.length > 0 ? deviceIds.value.map(String) : undefined,
    est_time: parseInt(form.estTime, 10) || 0,
    priority: form.priority,
  }
  return { ...params, ...timeoutParams(form.timeoutSeconds) }
}

function buildBody(command) {
  return {
    ...buildResourceParams(),
    node_id: selectedNodeId.value,
    command,
    target: buildTarget(),
  }
}

async function submitCommand() {
  if (submitBusy.value) return
  if (!nodeOnline.value) { toast('请先选择一个在线节点', 'error'); return }
  const command = joinCommandLines(form.command)
  if (!command) { toast('请输入命令', 'error'); return }
  let body
  try { body = buildBody(command) } catch (e) { toast(e.message, 'error'); return }

  submitting.value = true
  try {
    const data = await postCommand(body)
    toast(`任务已提交，队列位置 #${data.position}`, 'success')
    form.command = ''
    submitOpen.value = false
    loadQueue(true)
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    submitting.value = false
  }
}

async function onScriptSelected(event) {
  scriptError.value = ''
  scriptFile.value = null
  const file = event.target.files?.[0] || null
  event.target.value = ''
  if (!file) return
  if (file.size > MAX_SCRIPT_BYTES) {
    scriptError.value = '脚本过大（最多 32 KiB）'
    return
  }
  try {
    const buffer = await file.arrayBuffer()
    const bytes = new Uint8Array(buffer)
    if (bytes.includes(0)) throw new Error('脚本不能包含 NUL 字节')
    new TextDecoder('utf-8', { fatal: true }).decode(buffer)
  } catch (e) {
    scriptError.value = e.message || '脚本必须是 UTF-8 文本'
    return
  }
  scriptFile.value = file
}

async function submitUpload() {
  if (submitBusy.value) return
  if (!selectedNodeId.value) {
    toast('上传前必须手动选择一个节点', 'error')
    return
  }
  if (!nodeOnline.value) { toast('请先选择一个在线节点', 'error'); return }
  if (!scriptFile.value) { toast('请选择要上传的脚本文件', 'error'); return }
  let params
  try { params = buildResourceParams() } catch (e) {
    toast(e.message, 'error')
    return
  }
  const formData = new FormData()
  formData.append('node_id', selectedNodeId.value)
  formData.append('file', scriptFile.value, scriptFile.value.name)
  formData.append('params', JSON.stringify(params))
  submitting.value = true
  try {
    const data = await submitScript(formData)
    const name = data.script_name || scriptFile.value.name
    toast(`脚本任务已提交：${name}，队列位置 #${data.position}`, 'success')
    scriptFile.value = null
    submitOpen.value = false
    if (scriptInput.value) scriptInput.value.value = ''
    loadQueue(true)
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    submitting.value = false
  }
}

const commandLines = computed(() =>
  form.command.trim().split('\n').map(s => s.trim()).filter(Boolean))

async function submitBatch() {
  if (submitBusy.value) return
  if (!nodeOnline.value) { toast('请先选择一个在线节点', 'error'); return }
  const lines = commandLines.value
  if (lines.length < 2) { toast('批量执行至少需要 2 行命令', 'error'); return }
  let target, params
  try { target = buildTarget(); params = buildResourceParams() } catch (e) { toast(e.message, 'error'); return }
  const nodeId = selectedNodeId.value
  if (!window.confirm(
    `将提交 ${lines.length} 个任务（资源统一为 CPU=${form.cpu}, ` +
    `内存=${form.memory}${form.memUnit}, 设备=${deviceIds.value.length || form.deviceNum}）` +
    (params.timeout ? `\n每个任务执行 ${params.timeout} 秒后将被强制结束并清理。` : '') +
    '\n\n是否继续？')) return

  submittingBatch.value = true
  let ok = 0, fail = 0
  const failedLines = []
  for (let i = 0; i < lines.length; i++) {
    try {
      await postCommand({ ...params, node_id: nodeId, command: lines[i], target })
      ok++
    } catch { fail++; failedLines.push(lines[i]) }
  }
  submittingBatch.value = false
  toast(`批量提交完成: 成功 ${ok} 个, 失败 ${fail} 个`, fail ? 'error' : 'success')
  form.command = failedLines.join('\n')
  if (!fail) submitOpen.value = false
  loadQueue(true)
}

// ── 队列 ────────────────────────────────────────────────────
const queueMode = ref('mine')   // mine | all
const queue = ref([])           // 展平后的任务行
const query = ref('')
const filter = ref('all')
const filters = { all:'全部', running:'运行中', queued:'排队中', completed:'已完成', failed:'失败' }
const filtered = computed(() => {
  const needle = query.value.trim().toLowerCase()
  return queue.value.filter(t => (filter.value === 'all' || t.status === filter.value) &&
    [t.task_id,t.user_id,t.command].some(v => String(v || '').toLowerCase().includes(needle)))
})
const layoutKey = 'neuops.task-layout.' + (user.value?.username || 'anon')
const clampWidth = n => Math.max(28, Math.min(70, Number(n) || 42))
function readQueueWidth() {
  try {
    return clampWidth(JSON.parse(localStorage.getItem(layoutKey))?.horizontal)
  } catch { return 42 }
}
const queueWidth = ref(readQueueWidth())
const split = ref(null)
function rememberWidth() {
  try {
    localStorage.setItem(layoutKey, JSON.stringify({ horizontal: queueWidth.value }))
  } catch { /* 可禁用本地存储 */ }
}
function drag(event) {
  if (!event.currentTarget.hasPointerCapture(event.pointerId)) return
  const box = split.value.getBoundingClientRect()
  queueWidth.value = clampWidth(100 * (event.clientX - box.left) / box.width)
}
function resizeKey(event) {
  if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
  event.preventDefault()
  queueWidth.value = clampWidth(queueWidth.value + (event.key === 'ArrowLeft' ? -2 : 2))
  rememberWidth()
}
const queueLoading = ref(false)
const checked = ref([])
let queuePromise = null
let queuePending = false

async function loadQueue(force = false) {
  // Worker 较慢时禁止 8s 定时器叠加请求；交互触发只补跑最新一轮。
  if (queuePromise) {
    if (force) queuePending = true
    return queuePromise
  }
  if (!queueNodeId.value) {
    queue.value = []
    return
  }
  const requestNodeId = queueNodeId.value
  const requestMode = queueMode.value
  const isCurrent = () => requestNodeId === queueNodeId.value && requestMode === queueMode.value
  queuePromise = (async () => {
    queueLoading.value = true
    try {
      const data = requestMode === 'mine'
        ? await listMyQueue(requestNodeId) : await listMainQueue(requestNodeId)
      // A slower response from the previous node must not replace this node's queue.
      if (!isCurrent()) return
      queue.value = (data.queue || []).map(t => ({ ...t, node_id: requestNodeId }))
      checked.value = []
      if (logTask.value) {
        const fresh = queue.value.find(t => t.task_id === logTask.value.task_id
          && t.node_id === logNodeId.value)
        if (fresh) logTask.value = { ...fresh }
      }
    } catch (e) {
      if (isCurrent()) toast(e.message, 'error')
    } finally {
      queueLoading.value = false
    }
  })()
  try {
    return await queuePromise
  } finally {
    queuePromise = null
    if (queuePending) {
      queuePending = false
      void loadQueue()
    }
  }
}

watch(queueMode, () => loadQueue(true))
watch(queueNodeId, () => {
  logTask.value = null
  checked.value = []
  queue.value = []
  loadQueue(true)
})
watch([query,filter], () => { checked.value = [] })

// ── 标注（localStorage） ────────────────────────────────────
const markKey = computed(() => `neu_marks_${user.value?.username || 'anon'}`)
const marked = ref(loadMarks())
function loadMarks() {
  try { return new Set(JSON.parse(localStorage.getItem(markKey.value) || '[]')) } catch { return new Set() }
}
function saveMarks() {
  try { localStorage.setItem(markKey.value, JSON.stringify([...marked.value])) } catch { /* 忽略 */ }
}
function toggleMark(taskId) {
  if (marked.value.has(taskId)) marked.value.delete(taskId)
  else marked.value.add(taskId)
  saveMarks()
}

// ── 删除 ────────────────────────────────────────────────────
async function batchDelete() {
  if (!queueNodeId.value || !checked.value.length) return
  if (!window.confirm('确定删除所选任务吗？\n（运行中的任务将被强制终止）')) return
  try {
    const data = await deleteTasks({
      node_id: queueNodeId.value,
      task_ids: checked.value,
    })
    if (data && data.denied?.length) {
      toast(`已删除部分任务；被拒 ${data.denied.length} 个（非本人任务）`, 'error')
    } else {
      toast(data?.message || '已删除', 'success')
    }
    loadQueue(true)
  } catch (e) {
    toast(e.message, 'error')
  }
}

function toggleCheck(taskId) {
  const set = new Set(checked.value)
  if (set.has(taskId)) set.delete(taskId)
  else set.add(taskId)
  checked.value = [...set]
}

// ── 重跑 ────────────────────────────────────────────────────
const rerunOpen = ref(false)
const rerun = reactive({ task: null, command: '', cpu: 0, memory: 0, deviceNum: 0, timeoutSeconds: '' })
function openRerun(task) {
  if (task.submission_kind === 'script' || task.mode === 'script') {
    toast('脚本任务请重新上传脚本文件', 'error')
    return
  }
  rerun.task = task
  rerun.command = task.command || ''
  rerun.cpu = task.cpu || 0
  rerun.memory = memToGB(task.mem)
  rerun.deviceNum = task.device_num || 0
  rerun.timeoutSeconds = task.timeout_seconds ?? ''
  rerunOpen.value = true
}
async function confirmRerun() {
  if (!rerun.command.trim()) { toast('命令不能为空', 'error'); return }
  try {
    const params = timeoutParams(rerun.timeoutSeconds)
    const data = await postCommand({
      ...params,
      node_id: rerun.task.node_id || queueNodeId.value,
      command: rerun.command.trim(),
      cpu: rerun.cpu,
      memory: rerun.memory,
      mem_unit: 'GB',
      device_num: rerun.deviceNum,
      priority: rerun.task.priority || 0,
      target: { type: 'host' },
    })
    toast(`已重新提交，队列位置 #${data.position}`, 'success')
    rerunOpen.value = false
    loadQueue(true)
  } catch (e) {
    toast(e.message, 'error')
  }
}

// ── 日志 ────────────────────────────────────────────────────
const logTask = ref(null)
const logNodeId = ref('')
function viewTaskLog(task) {
  logTask.value = { ...task }
  logNodeId.value = task.node_id || queueNodeId.value || ''
}

// ── 节点管理入口 ────────────────────────────────────────────
function manageNodes() {
  if (user.value?.role === 'admin') window.location.href = '/admin/nodes'
  else toast('仅管理员可管理节点', 'error')
}

// ── 轮询 ────────────────────────────────────────────────────
let nodesTimer = null
let queueTimer = null
onMounted(() => {
  loadNodes(true)
  nodesTimer = setPolling(() => loadNodes(false), 60000)
  queueTimer = setPolling(() => loadQueue(), 8000)
})
onBeforeUnmount(() => {
  if (nodesTimer) nodesTimer()
  if (queueTimer) queueTimer()
})
</script>

<template>
  <div class="task-page">
    <div class="page-head">
      <h1 class="page-title">任务</h1>
      <div class="node-tabs">
        <button v-for="n in nodes" :key="n.node_id" class="btn btn-ghost" :class="{current: queueNodeId === n.node_id}"
                @click="selectNode(n.node_id)">
          <span class="status-dot" :class="n.status" /> {{ n.name }}
          <span class="small">{{ n.status === 'online' ? n.idle_devices + '/' + n.total_devices + ' 空闲' : '离线' }}</span>
        </button>
      </div>
      <div class="page-actions">
        <button class="btn btn-ghost" @click="resourcesOpen = true"><Icon name="server" :size="15"/> 资源 / 选卡</button>
        <button class="btn btn-primary" @click="openSubmit">
          <Icon name="plus" :size="14" /> 新建任务
        </button>
      </div>
    </div>
    <Drawer v-model="resourcesOpen" title="节点资源与选卡">
          <NodeList
            :nodes="nodes"
            :selected-id="selectedNodeId"
            :busy="nodesBusy"
            :device-ids="deviceIds"
            :sandboxes="sandboxes"
            :my-username="user?.username"
            :is-admin="user?.role === 'admin'"
            @select="selectNode"
            @refresh="() => loadNodes(true)"
            @manage="manageNodes"
            @update:device-ids="v => deviceIds = v"
            @release="releaseSandbox"
          />
      <template #footer>
        <button class="btn btn-primary" @click="resourcesOpen = false">{{ returnToSubmit ? '返回新建任务' : '完成' }}</button>
      </template>
    </Drawer>
    <div class="tasks-layout" ref="split" :class="{ 'with-log': !!logTask }"
         :style="{ '--ratio': queueWidth + '%' }">
      <div class="col-mid">
        <!-- 队列 -->
        <div class="card queue-card">
          <div class="card-head">
            <div class="tabs">
              <button class="tab" :class="{ active: queueMode === 'mine' }"
                      @click="queueMode = 'mine'">
                我的队列
              </button>
              <button class="tab" :class="{ active: queueMode === 'all' }"
                      @click="queueMode = 'all'">
                全部队列
              </button>
            </div>
            <span class="grow" />
            <button class="btn btn-ghost btn-icon" title="刷新队列"
                    :class="{ spin: queueLoading }" @click="loadQueue(true)">
              <Icon name="refresh" :size="14" />
            </button>
          </div>

          <div class="filters">
            <div class="tabs"><button v-for="(label, key) in filters" :key="key" class="tab"
              :class="{ active: filter === key }" @click="filter = key">{{ label }}
              <span class="count">{{ key === 'all' ? queue.length : queue.filter(t => t.status === key).length }}</span>
            </button></div>
            <input class="input" v-model="query" type="search" placeholder="搜索任务、用户或命令" aria-label="搜索任务">
          </div>
          <div v-if="checked.length" class="row"
               style="padding:8px 14px;border-bottom:1px solid var(--border);background:var(--surface-2)">
            <span class="small">已选 {{ checked.length }} 项</span>
            <span class="grow" />
            <button class="btn btn-ghost btn-sm" @click="checked = []">取消</button>
            <button class="btn btn-danger btn-sm" @click="batchDelete">
              <Icon name="trash" :size="13" /> 删除选中
            </button>
          </div>

          <div class="card-body flush">
            <div v-if="!queueNodeId" class="empty-state">{{ nodesBusy ? '正在加载节点…' : '暂无节点' }}</div>
            <QueueList v-else
              :tasks="filtered"
              :active="logTask"
              :my-username="user?.username"
              :checked="checked"
              :marked="[...marked]"
              @select-task="viewTaskLog"
              @toggle-check="toggleCheck"
              @toggle-mark="toggleMark"
              @rerun="openRerun"
            />
          </div>
        </div>
      </div>

      <div v-if="logTask" class="divider" role="separator" tabindex="0" aria-label="调整队列与日志占比"
           :aria-valuenow="Math.round(queueWidth)" :aria-valuemin="28" :aria-valuemax="70"
           aria-orientation="vertical"
           @pointerdown.prevent="$event.currentTarget.setPointerCapture($event.pointerId)"
           @pointermove="drag" @lostpointercapture="rememberWidth" @keydown="resizeKey" />
      <div v-if="logTask" class="col-log">
        <TaskLog
          :task="logTask"
          :node-id="logNodeId"
          @close="logTask = null"
        />
      </div>
    </div>

    <Drawer v-model="submitOpen" title="新建任务" centered :busy="submitBusy">
      <template #description>
        <p class="field-hint drawer-description">关闭后保留本页输入，提交成功后自动收起。</p>
      </template>
      <fieldset class="submit-fields" :disabled="submitBusy">
        <div class="submit-context">
          <label class="field">
            <span class="field-label">执行节点</span>
            <select class="select" :value="selectedNodeId || ''"
                    @change="selectNode($event.target.value || null)">
              <option value="">请选择节点</option>
              <option v-for="node in nodes" :key="node.node_id" :value="node.node_id"
                      :disabled="node.status !== 'online'">
                {{ node.name }}{{ node.status === 'online' ? '' : '（离线）' }}
              </option>
            </select>
          </label>
          <div class="submit-selection">
            <span v-if="deviceIds.length" class="selected-devices">已指定卡 {{ deviceIds.join('、') }}</span>
            <span v-else class="field-hint">未指定卡号时按卡数自动分配</span>
            <button class="btn btn-ghost btn-sm" @click="adjustCards">调整选卡</button>
          </div>
        </div>
        <div class="tabs mb-8">
          <button class="tab" :class="{ active: submitMode === 'command' }"
                  @click="submitMode = 'command'">命令</button>
          <button class="tab" :class="{ active: submitMode === 'script' }"
                  @click="submitMode = 'script'">上传脚本</button>
        </div>
        <p class="field-hint" style="margin-top:-4px">
          命令模式：命令文本按原有规则在队列/详情中可见。
          脚本模式：其他用户只看到文件名，脚本正文不进入提交登记；但脚本自己打印到日志的内容仍可见。
        </p>
        <div class="input-row task-fields">
          <div class="field" style="flex:1">
            <label class="field-label">CPU <span class="field-hint">核心数，0 不限制</span></label>
            <Stepper v-model="form.cpu" :min="0" :max="256" />
          </div>
          <div class="field" style="flex:1">
            <label class="field-label">内存 <span class="field-hint">0 不限制</span></label>
            <div class="row memory-input">
              <Stepper v-model="form.memory" :min="0" :max="memMax" />
              <div class="tabs" style="transform:scale(.92)">
                <button class="tab" :class="{ active: form.memUnit === 'GB' }"
                        @click="form.memUnit = 'GB'">GB</button>
                <button class="tab" :class="{ active: form.memUnit === 'MB' }"
                        @click="form.memUnit = 'MB'">MB</button>
              </div>
            </div>
          </div>
          <div class="field" style="flex:1">
            <label class="field-label">设备 <span class="field-hint">卡数</span></label>
            <span v-if="deviceIds.length" class="selected-devices">已指定卡 {{ deviceIds.join('、') }}</span>
            <Stepper v-else v-model="form.deviceNum" :min="0" :max="selectedNode?.total_devices ?? 16" />
            <span class="field-hint">在节点的卡明细中勾选具体卡号</span>
          </div>
        </div>

        <div v-if="submitMode === 'command'" class="field">
          <label class="field-label">命令 <span class="field-hint">每行一条，自动 && 拼接，\ 续行</span></label>
          <textarea v-model="form.command" class="textarea mono" rows="4"
                    placeholder="nvidia-smi&#10;python train.py" />
        </div>

        <div v-else class="field">
          <label class="field-label">
            Shell 脚本
            <span class="field-hint">Bash · UTF-8 · ≤32 KiB；队列只显示文件名</span>
          </label>
          <input ref="scriptInput" type="file" class="input"
                 accept=".sh,.bash,text/x-shellscript,application/x-sh,text/plain"
                 @change="onScriptSelected">
          <p v-if="scriptFile" class="field-hint">
            已选择：{{ scriptFile.name }}（{{ scriptFile.size }} 字节）
          </p>
          <p v-if="scriptError" class="text-danger small">{{ scriptError }}</p>
          <p class="field-hint">
            脚本正文只通过该节点 Worker 的 Host 环境变量传递，不写入 NeuOps
            的提交登记，也不会展示给其他用户；普通命令仍按原有方式保存和展示。
            脚本自身打印的密钥会出现在执行日志中，请勿在脚本里输出密钥。
          </p>
        </div>

        <div class="input-row task-fields">
          <div v-if="submitMode === 'command'" class="field grow">
            <label class="field-label">执行目标</label>
            <select v-model="form.targetType" class="select">
              <option value="host">Host</option>
              <option value="docker_existing">已有 Docker 容器</option>
            </select>
          </div>
          <div class="field">
            <label class="field-label">优先级</label>
            <select v-model.number="form.priority" class="select">
              <option :value="0">普通</option>
              <option :value="1">赶论文</option>
            </select>
          </div>
          <div class="field">
            <label class="field-label">预估耗时 <span class="field-hint">min</span></label>
            <input v-model="form.estTime" type="number" min="0" class="input"
                   placeholder="选填">
          </div>
        </div>

        <TaskTimeoutField v-model="form.timeoutSeconds" />

        <div v-if="submitMode === 'command' && form.targetType === 'docker_existing'" class="input-row task-fields">
          <div class="field grow">
            <label class="field-label">容器 <span class="field-hint">名称或 ID，必填</span></label>
            <input v-model="form.container" class="input" placeholder="training-01">
          </div>
          <div class="field grow">
            <label class="field-label">容器工作目录 <span class="field-hint">可选</span></label>
            <input v-model="form.containerWorkdir" class="input" placeholder="/workspace">
          </div>
          <div class="field grow">
            <label class="field-label">容器用户 <span class="field-hint">可选</span></label>
            <input v-model="form.containerUser" class="input" placeholder="root 或 1000:1000">
          </div>
        </div>
        <div v-if="submitMode === 'command' && form.targetType === 'docker_existing'" class="field">
          <label class="field-label">环境变量 <span class="field-hint">每行 KEY=VALUE</span></label>
          <textarea v-model="form.containerEnv" class="textarea mono" rows="2"
                    placeholder="MODEL=resnet50" />
        </div>
      </fieldset>
      <template #footer>
        <div class="submit-actions">
          <button class="btn" :disabled="submitBusy" @click="submitOpen = false">收起</button>
          <span class="grow" />
          <button v-if="submitMode === 'command'" class="btn btn-primary"
                  :disabled="!nodeOnline || submitting || submittingBatch"
                  @click="submitCommand">
            <Icon name="play" :size="14" />
            {{ submitting ? '提交中…' : '提交命令' }}
          </button>
          <button v-else class="btn btn-primary"
                  :disabled="!nodeOnline || !scriptFile || submitting || submittingBatch"
                  @click="submitUpload">
            <Icon name="play" :size="14" />
            {{ submitting ? '提交中…' : '提交脚本' }}
          </button>
          <button v-if="submitMode === 'command'" class="btn"
                  :disabled="!nodeOnline || submitting || submittingBatch
                             || commandLines.length < 2"
                  @click="submitBatch">
            批量执行（{{ commandLines.length }} 个任务）
          </button>
          <span v-if="!nodeOnline" class="text-3 small">手动选择在线节点后可提交</span>
          <span v-else-if="submitMode === 'script' && !scriptFile" class="text-3 small">
            请选择脚本文件
          </span>
        </div>
      </template>
    </Drawer>

    <!-- 重跑弹窗 -->
    <Modal v-model="rerunOpen" title="重新执行命令">
      <div class="field">
        <label class="field-label">命令</label>
        <textarea v-model="rerun.command" class="textarea mono" rows="8" />
      </div>
      <div class="input-row task-fields">
        <div class="field">
          <label class="field-label">CPU</label>
          <input v-model.number="rerun.cpu" type="number" min="0" class="input">
        </div>
        <div class="field">
          <label class="field-label">内存 (GB)</label>
          <input v-model.number="rerun.memory" type="number" min="0" class="input">
        </div>
        <div class="field">
          <label class="field-label">设备数</label>
          <input v-model.number="rerun.deviceNum" type="number" min="0" class="input">
        </div>
      </div>
      <TaskTimeoutField v-model="rerun.timeoutSeconds" />
      <template #footer>
        <button class="btn" @click="rerunOpen = false">取消</button>
        <button class="btn btn-primary" @click="confirmRerun">确认执行</button>
      </template>
    </Modal>


  </div>
</template>

<style scoped>
.task-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 160px), 1fr)); }
.task-fields > .field { min-width: 0; }
.memory-input { flex-wrap: wrap; gap: 6px; }
.selected-devices { padding: 7px 9px; border-radius: var(--radius-sm); background: var(--accent-soft); color: var(--accent); font-size: 12px; overflow-wrap: anywhere; }
.drawer-description { margin: 5px 0 0; line-height: 1.5; }
.submit-fields { min-width: 0; margin: 0; padding: 0; border: 0; }
.submit-context { margin-bottom: 18px; padding-bottom: 14px; border-bottom: 1px solid var(--border); }
.submit-context .field { margin-bottom: 8px; }
.submit-selection { display: flex; gap: 8px; align-items: center; justify-content: space-between; flex-wrap: wrap; }
.submit-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.submit-actions > .small { flex-basis: 100%; text-align: right; }
 :global(.main:has(.task-page)) { max-width:none; padding-bottom:18px; min-width:0; }
.task-page{display:flex;flex-direction:column;height:calc(100dvh - 44px);min-height:480px}
.node-tabs{display:flex;min-width:0;gap:4px;overflow:auto}
.node-tabs button{flex:none}
.current{color:var(--accent);background:var(--accent-soft)}
.page-actions{flex:none}
.tasks-layout{display:flex;min-height:0;flex:1}
.col-mid,.col-log{min-width:0;min-height:0;flex:1}
.with-log .col-mid{flex:0 0 var(--ratio)}
.divider{flex:0 0 16px;display:grid;place-items:center;cursor:col-resize;touch-action:none}
.divider::before{content:'';width:4px;height:32px;background:var(--border-strong);border-radius:4px}
.divider:hover::before,.divider:focus::before{background:var(--accent)}
.queue-card{height:100%;display:flex;flex-direction:column}
.queue-card .card-head,.filters{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.filters{justify-content:space-between;padding:10px 14px;border-bottom:1px solid var(--border)}
.filters .tabs{min-width:0;overflow:auto}
.filters .tab{padding:5px 8px;white-space:nowrap}
.filters .input{width:200px;min-width:115px;max-width:100%;flex:1;max-inline-size:270px;padding:6px 10px;font-size:12px}
.queue-card .card-body{flex:1;min-height:0;overflow:auto;container-type:inline-size}
@media(max-width:1000px){
 .task-page{height:auto}.page-head{flex-wrap:wrap}.node-tabs{flex:1 0 100%}.page-actions{flex-wrap:wrap;max-width:100%}
 .tasks-layout{flex-direction:column;gap:12px}.divider{display:none}
 .tasks-layout .col-mid{flex:0 0 60dvh}.col-log{flex:none;height:65dvh}
}
</style>
