/** Exercise node/card selection and actual task-submit Vue setup code. */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript, compileTemplate } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import { renderToString } from '@vue/server-renderer'
import * as format from '../src/shared/format.js'
import * as devices from '../src/features/nodes/devices.js'
import * as settings from '../src/features/nodes/settings.js'
import * as timing from '../src/features/tasks/timing.js'
import { timeoutParams, MAX_TIMEOUT_SECONDS } from '../src/features/tasks/timeout.js'

const intervals = new Set()
const original = { setInterval, clearInterval, window: globalThis.window, document: globalThis.document, localStorage: globalThis.localStorage }
globalThis.setInterval = fn => { intervals.add(fn); return fn }
globalThis.clearInterval = fn => intervals.delete(fn)
globalThis.document = { hidden: false, addEventListener() {}, removeEventListener() {} }
globalThis.localStorage = { getItem: () => null, setItem() {} }
let confirmations = 0
globalThis.window = { confirm: () => { confirmations++; return true } }
const renderer = Vue.createRenderer({
  createComment: () => ({}), createText: () => ({}), createElement: () => ({}),
  insert() {}, remove() {}, setText() {}, setElementText() {}, patchProp() {},
  parentNode: () => null, nextSibling: () => null,
})
const noComponent = { render: () => null }
const messages = []
const store = { authRO: { user: { id: 'u1', username: 'alice', role: 'user' } }, toast: text => messages.push(text) }

function component(path, api = {}, withTemplate = false) {
  const { descriptor } = parse(readFileSync(new URL(path, import.meta.url), 'utf8'))
  const script = compileScript(descriptor, { id: 'task-controls-test' })
  const dependencies = Object.entries(script.imports).map(([name, binding]) => {
    let value
    if (binding.source === 'vue') value = Vue[binding.imported]
    else if (binding.source === 'vue-router') value = () => binding.imported === 'useRoute'
      ? { query: api.query || {} } : { replace: api.replace }
    else if (binding.source.endsWith('/devices')) value = devices[binding.imported]
    else if (binding.source.endsWith('/settings')) value = settings[binding.imported]
    else if (binding.source === '../../../shared/format') value = format[binding.imported]
    else if (binding.source === '../timing') value = timing[binding.imported]
    else if (binding.source === '../../../shared/store') value = store[binding.imported]
    else if (binding.source === '../../../shared/composables/polling') value = (fn, ms) => {
      const timer = setInterval(fn, ms)
      return () => clearInterval(timer)
    }
    else if (binding.source === '../../../shared/ui/Drawer.vue') value = component('../src/shared/ui/Drawer.vue', api, true)
    else if (binding.source === '../timeout') value = timeoutParams
    else if (binding.source.endsWith('/api')) value = api[binding.imported]
    else value = noComponent
    return [name, value]
  })
  const code = script.content.replace(/^import[\s\S]*?from\s+['"][^'"]+['"]\s*$/gm, '').replace('export default', 'return')
  const result = new Function(...dependencies.map(([name]) => name), code)(...dependencies.map(([, value]) => value))
  if (withTemplate) {
    const template = compileTemplate({ source: descriptor.template.content, filename: path, id: 'task-controls-test', compilerOptions: { bindingMetadata: script.bindings } })
    assert.deepEqual(template.errors, [])
    const render = template.code.replace(/^import \{([^}]*)\} from "vue"/, (_, names) => `const {${names.replace(/ as /g, ': ')}} = __vue`).replace('export function render', 'return function render')
    result.render = new Function('__vue', render)(Vue)
  } else result.render = () => null
  return result
}
function mount(path, props = {}, api = {}) {
  let vm
  const loaded = component(path, api)
  const app = renderer.createApp({ render: () => Vue.h(loaded, { ...props, ref: value => { vm = value } }) })
  app.mount({})
  return { state: () => vm.$.setupState, unmount: () => app.unmount() }
}
async function flush() { await Vue.nextTick(); await new Promise(resolve => setImmediate(resolve)); await Vue.nextTick() }

const nodes = [
  { node_id: 'a', name: 'Node A', status: 'online', total_devices: 3, idle_devices: 2, dev_status: { 0: 0, 1: 1, 2: 0 } },
  { node_id: 'b', name: 'Node B', status: 'online', total_devices: 3, idle_devices: 2, dev_status: { 0: 0, 1: 1, 2: 0 }, device_telemetry: { available: true, stale: false, devices: [
    { minor: 0, numa_node: 1, scheduler_free: true, protected: true, protected_idle: true },
    { minor: 1, scheduler_free: false }, { minor: 2, scheduler_free: true, mapping_certain: false },
  ] } },
]
try {
  // Drawer traps focus, restores scrolling/focus, and cannot dismiss in flight.
  const focusOrigin = Vue.markRaw({ isConnected: true, focus() { document.activeElement = focusOrigin } })
  document.body = { style: { overflow: 'auto' } }
  document.activeElement = focusOrigin
  const drawerProps = Vue.reactive({ modelValue: false, busy: false, title: '新建任务' })
  drawerProps['onUpdate:modelValue'] = value => { drawerProps.modelValue = value }
  const drawer = mount('../src/shared/ui/Drawer.vue', drawerProps)
  const first = Vue.markRaw({ getClientRects: () => [1], focus() { document.activeElement = first } })
  const last = Vue.markRaw({ getClientRects: () => [1], focus() { document.activeElement = last } })
  const panel = Vue.markRaw({ focus() { document.activeElement = panel }, querySelectorAll: () => [first, last] })
  drawer.state().panel = panel
  drawerProps.modelValue = true
  await flush()
  assert.equal(document.body.style.overflow, 'hidden')
  assert.equal(document.activeElement, panel)
  const key = (name, shiftKey = false) => ({ key: name, shiftKey, preventDefault() {}, stopPropagation() {} })
  drawer.state().onKeydown(key('Tab'))
  assert.equal(document.activeElement, first)
  drawer.state().onKeydown(key('Tab', true))
  assert.equal(document.activeElement, last)
  drawerProps.busy = true
  await flush()
  drawer.state().onKeydown(key('Escape'))
  assert.equal(drawerProps.modelValue, true)
  drawerProps.busy = false
  await flush()
  drawer.state().onKeydown(key('Escape'))
  await flush()
  assert.equal(drawerProps.modelValue, false)
  assert.equal(document.body.style.overflow, 'auto')
  assert.equal(document.activeElement, focusOrigin)
  drawerProps.modelValue = true
  await flush()
  drawer.unmount()
  assert.equal(document.body.style.overflow, 'auto')
  delete document.body
  delete document.activeElement

  const pageHTML = await renderToString(Vue.createSSRApp(component('../src/features/tasks/pages/TasksView.vue', {}, true)))
  assert.ok(pageHTML.includes('新建任务'))
  assert.ok(pageHTML.includes('queue-card'))
  assert.ok(!pageHTML.includes('全部节点'))
  assert.doesNotMatch(pageHTML, /切换上下|切换左右|切换队列与日志布局/)
  const queueHTML = await renderToString(Vue.createSSRApp(
    component('../src/features/tasks/components/QueueList.vue', {}, true),
    { tasks: [{ task_id: 'q1', user_id: 'alice', command: 'python train.py', status: 'queued', position: 1 }] },
  ))
  assert.match(queueHTML, />用户<.*>排位<.*>任务</s)
  assert.match(queueHTML, />alice<.*>1<.*>train\.py</s)
  assert.ok(!pageHTML.includes('核心数'), 'submission parameters are absent from the main page when the drawer is closed')

  assert.doesNotMatch(pageHTML, /资源 \/ 选卡|节点资源与选卡/)
  const pickerPath = '../src/features/tasks/components/DevicePicker.vue'
  const props = Vue.reactive({ node: nodes[1], deviceIds: [] })
  props['onUpdate:deviceIds'] = ids => { props.deviceIds = ids }
  const picker = mount(pickerPath, props)
  const cards = picker.state().cards
  picker.state().toggleDevice(cards[1])
  assert.deepEqual(props.deviceIds, [1], 'busy cards may be queued')
  await flush()
  picker.state().toggleDevice(cards[0])
  assert.deepEqual(props.deviceIds, [0, 1])
  await flush()
  picker.state().toggleDevice(cards[2])
  assert.deepEqual(props.deviceIds, [0, 1], 'ambiguous identity cannot be selected')
  picker.state().toggleDevice(cards[0])
  assert.deepEqual(props.deviceIds, [1])
  assert.equal(devices.canSelectDevice({ ...nodes[0], status: 'offline' }, cards[0]), false)
  picker.unmount()
  const pickerHTML = await renderToString(Vue.createSSRApp(component(pickerPath, {}, true), props))
  assert.match(pickerHTML, /NUMA 1.*保护池.*拓扑未知.*占用中.*不可指定/s)
  assert.equal((pickerHTML.match(/aria-pressed="true"/g) || []).length, 1)
  const legacyHTML = await renderToString(Vue.createSSRApp(component(pickerPath, {}, true), { node: nodes[0], deviceIds: [] }))
  assert.equal((legacyHTML.match(/aria-pressed=/g) || []).length, 3)

  const nodePath = '../src/features/nodes/components/NodeList.vue'
  const nodeHTML = await renderToString(Vue.createSSRApp(component(nodePath, {}, true), { nodes }))
  assert.equal((nodeHTML.match(/在此提交任务/g) || []).length, 2)
  assert.match(nodeHTML, /NUMA 1.*保护池.*卡号映射待确认/s)
  assert.doesNotMatch(nodeHTML, /type="checkbox"|指定卡号|选卡/)
  const released = []
  const listProps = Vue.reactive({ nodes, selectedId: 'b', myUsername: 'alice', isAdmin: false, onRelease: e => released.push(e) })
  const view = mount(nodePath, listProps)
  view.state().askRelease({ owner: 'bob', name: 'other' })
  view.state().askRelease({ owner: 'alice', name: 'own' })
  assert.deepEqual(released, [{ nodeId: 'b', name: 'own' }])
  listProps.isAdmin = true
  await flush()
  view.state().askRelease({ owner: 'bob', name: 'other' })
  assert.deepEqual(released[1], { nodeId: 'b', name: 'other' })
  view.unmount()

  const refreshes = []
  let oldSandboxes
  const monitor = mount('../src/features/nodes/pages/ResourcesView.vue', {}, {
    getAllNodes: async live => { refreshes.push(live); return { nodes } },
    listSandboxes: id => id === 'a' ? new Promise(resolve => { oldSandboxes = resolve })
      : Promise.resolve({ sandboxes: [{ name: 'b1' }] }),
  })
  await flush()
  assert.equal(intervals.size, 1)
  const poll = [...intervals][0]
  await poll()
  monitor.state().autoRefresh = false
  await poll()
  await monitor.state().refresh(true)
  assert.deepEqual(refreshes, [true, false, true])
  const old = monitor.state().toggleSandboxes('a')
  await monitor.state().toggleSandboxes('b')
  oldSandboxes({ sandboxes: [{ name: 'a1' }] })
  await old
  assert.equal(monitor.state().sandboxes[0].name, 'b1')
  monitor.unmount()
  assert.equal(intervals.size, 0)
  const timeoutHTML = await renderToString(Vue.createSSRApp(component('../src/features/tasks/components/TaskTimeoutField.vue', {}, true), { modelValue: '' }))
  assert.ok(timeoutHTML.includes('危险参数'))
  assert.ok(timeoutHTML.includes('强制结束任务'))
  assert.ok(timeoutHTML.includes('优先调度'))
  assert.doesNotMatch(timeoutHTML, /<details[^>]*\bopen\b/)

  const taskLog = component('../src/features/tasks/components/TaskLog.vue', {}, true)
  const queued = await renderToString(Vue.createSSRApp(taskLog, {
    task: { status: 'queued', est_time: 140, eta: 30, timeout_seconds: 3600 },
  }))
  assert.match(queued, /预估耗时<\/span><span class="v">140 分钟/)
  assert.ok(queued.includes(format.etaText(30)))
  assert.ok(queued.includes('1 小时'))
  const completed = await renderToString(Vue.createSSRApp(taskLog, {
    task: {
      status: 'completed', created_at: 1000, started_at: 1120,
      execution_started_at: 1150,
      finished_at: 1300, est_time: 10,
    },
  }))
  assert.ok(completed.includes('开始时间'))
  assert.ok(completed.includes('结束时间'))
  assert.ok(completed.includes('排队时长</span><span class="v">2m30s'))
  assert.ok(completed.includes('实际运行时长</span><span class="v">2m30s'))
  assert.equal(format.taskDeviceCount({ device_num: 0, device_ids: ['0', '2'] }), 2)
  assert.equal(format.taskDeviceCount({ device_num: 0, devices: ['234:0', '234:2'] }), 2)
  assert.equal(format.taskDeviceCount({ device_num: 1, device_ids: [] }), 1)
  for (const est_time of [0, undefined]) {
    const running = await renderToString(Vue.createSSRApp(taskLog, { task: { status: 'running', est_time } }))
    assert.match(running, /预估耗时<\/span><span class="v">未设置/)
    assert.ok(!running.includes('预计等待'))
  }

  for (const value of ['', ' ', null, undefined]) assert.deepEqual(timeoutParams(value), {})
  for (const value of [0, -1, 'bad', 'Infinity', true, MAX_TIMEOUT_SECONDS + 1]) assert.throws(() => timeoutParams(value))
  assert.deepEqual(timeoutParams('12.5'), { timeout: 12.5 })
  const command = 'python train.py --name ' + '训练模型'.repeat(80)
  assert.ok(format.truncateCommand(command).endsWith('…'))
  assert.equal(Array.from(format.truncateCommand(command)).length, 121)
  assert.equal(format.truncateCommand('echo a\n  echo b'), 'echo a echo b')

  const submitted = []
  const uploaded = []
  const rejectedCommands = new Set()
  let afterSubmit = null
  const queueRequests = []
  let availableNodes = nodes
  let queueHandler = async id => ({ queue: [{ task_id: id + '-task' }] })
  const api = {
    getAllNodes: async () => ({ nodes: availableNodes }), listSandboxes: async () => ({ sandboxes: [] }),
    listMainQueue: async id => { queueRequests.push(['all', id]); return { queue: [] } },
    listMyQueue: async id => { queueRequests.push(['mine', id]); return queueHandler(id) },
    submitCommand: async body => { if (rejectedCommands.has(body.command)) throw new Error('submit failed'); submitted.push(structuredClone(body)); afterSubmit?.(); return { position: 1 } },
    submitScript: async data => { uploaded.push(JSON.parse(data.get('params'))); return { position: 1, script_name: 'setup.sh' } },
    deleteTasks: async () => ({}),
  }
  const tasksPath = '../src/features/tasks/pages/TasksView.vue'
  for (const id of ['b', 'removed', 'offline']) {
    const replacements = []
    const linked = mount(tasksPath, {}, {
      ...api, query: { submit: id }, replace: to => replacements.push(to),
      getAllNodes: async () => ({ nodes: [...nodes, { node_id: 'offline', status: 'offline' }] }),
    })
    await flush()
    assert.deepEqual(replacements, [{ name: 'tasks', query: {} }])
    assert.equal(linked.state().submitOpen, id === 'b')
    assert.equal(linked.state().selectedNodeId, id === 'b' ? id : null)
    assert.deepEqual(queueRequests.splice(0), [['mine', id === 'b' ? id : 'a']])
    assert.equal(submitted.length, 0, 'resource link never submits a command')
    linked.unmount()
  }
  const tasks = mount(tasksPath, {}, api)
  await flush()
  const state = tasks.state()
  assert.deepEqual(queueRequests, [['mine', 'a']], 'load only the first node on entry')
  assert.equal(state.queue[0].node_id, 'a')
  state.queueMode = 'all'
  await flush()
  assert.deepEqual(queueRequests.at(-1), ['all', 'a'])
  state.queueMode = 'mine'
  await flush()
  assert.equal(state.queueWidth, 42)
  state.resizeKey({ key: 'ArrowDown' })
  assert.equal(state.queueWidth, 42)
  state.resizeKey({ key: 'ArrowRight', preventDefault() {} })
  assert.equal(state.queueWidth, 44)
  state.queue = [{task_id:"a",status:"running"}, {task_id:"b",status:"queued",command:"Train"}]
  state.filter = "queued"
  state.query = "train"
  assert.deepEqual(state.filtered.map(t => t.task_id), ["b"])
  state.filter = "all"
  state.query = ""
  state.queue = []
  assert.equal(state.submitOpen, false)
  state.openSubmit()
  assert.equal(state.selectedNodeId, null)
  state.form.command = command
  await state.submitCommand()
  assert.equal(submitted.length, 0, 'a node must be explicitly selected')
  assert.equal(state.submitOpen, true, 'validation failure keeps the drawer open')
  state.selectNode('b')
  assert.equal(state.manualCards, false)
  state.form.deviceNum = 0
  assert.equal(state.buildResourceParams().device_num, 0, 'CPU only')
  state.form.deviceNum = 2
  state.setManualCards(true)
  await state.submitCommand()
  assert.equal(submitted.length, 0, 'empty manual selection cannot fall back to auto allocation')
  state.deviceIds = [2]
  assert.throws(() => state.buildResourceParams(), /不可指定/)
  state.deviceIds = [1]
  state.setManualCards(false)
  assert.deepEqual(state.deviceIds, [])
  assert.equal(state.buildResourceParams().device_num, 2)
  assert.equal(state.buildResourceParams().device_ids, undefined)
  state.setManualCards(true)
  state.deviceIds = [1]
  state.selectNode('a')
  assert.deepEqual(state.deviceIds, [], 'different nodes never share card selection')
  assert.equal(state.manualCards, false)
  state.setManualCards(true)
  state.deviceIds = [0]
  state.submitOpen = false
  state.openSubmit()
  assert.equal(state.form.command, command)
  assert.equal(state.selectedNodeId, 'a')
  assert.deepEqual(state.deviceIds, [0])
  await flush()
  await state.submitCommand()
  assert.equal(state.submitOpen, false, 'successful submission reveals the queue')
  assert.equal(submitted[0].command, command, 'preview truncation never changes submitted command')
  assert.deepEqual(submitted[0].device_ids, ['0'])
  assert.equal(submitted[0].device_num, 0)
  assert.equal(Object.hasOwn(submitted[0], 'timeout'), false)
  state.selectNode('a')
  assert.deepEqual(state.deviceIds, [0], 'selecting the current node must keep checked cards')
  state.openSubmit()
  state.form.command = command
  rejectedCommands.add(command)
  await state.submitCommand()
  assert.equal(state.submitOpen, true)
  assert.equal(state.form.command, command)
  rejectedCommands.clear()
  state.form.timeoutSeconds = '12.5'
  await state.submitCommand()
  assert.equal(submitted.at(-1).timeout, 12.5)

  state.scriptFile = new File(['echo safe'], 'setup.sh', { type: 'text/plain' })
  state.submitMode = 'script'
  state.openSubmit()
  state.submitOpen = false
  state.openSubmit()
  assert.equal(state.scriptFile.name, 'setup.sh')
  await state.submitUpload()
  assert.equal(state.submitOpen, false)
  state.submitMode = 'command'
  assert.equal(uploaded[0].timeout, 12.5)
  assert.deepEqual(uploaded[0].device_ids, ['0'])

  state.form.command = 'echo one\necho two'
  state.form.timeoutSeconds = '-1'
  const before = submitted.length
  const beforeConfirm = confirmations
  await state.submitBatch()
  assert.equal(submitted.length, before)
  assert.equal(confirmations, beforeConfirm, 'invalid timeout is rejected before batch confirmation')
  state.form.timeoutSeconds = 45
  afterSubmit = () => { afterSubmit = null; state.selectNode('b') }
  await state.submitBatch()
  assert.equal(submitted.length, before + 2)
  assert.ok(submitted.slice(-2).every(body => body.node_id === 'a' && body.timeout === 45))
  assert.ok(submitted.slice(-2).every(body => body.device_ids.join() === '0'), 'batch freezes node/card parameters')

  state.selectNode('a')
  state.openSubmit()
  state.form.command = 'echo ok\necho failed'
  rejectedCommands.add('echo failed')
  await state.submitBatch()
  assert.equal(state.submitOpen, true)
  assert.equal(state.form.command, 'echo failed', 'only failed batch lines remain for retry')
  rejectedCommands.clear()
  await state.submitCommand()
  assert.equal(state.submitOpen, false)

  state.openRerun({ task_id: 'old', node_id: 'a', command, timeout_seconds: 90, device_num: 1 })
  assert.equal(state.rerun.command, command)
  assert.equal(state.rerun.timeoutSeconds, 90)
  await state.confirmRerun()
  assert.equal(submitted.at(-1).timeout, 90)
  assert.equal(submitted.at(-1).command, command)
  state.openRerun({ task_id: 'old', node_id: 'a', command, timeout_seconds: 90 })
  state.rerun.timeoutSeconds = ''
  await state.confirmRerun()
  assert.equal(Object.hasOwn(submitted.at(-1), 'timeout'), false)
  state.selectNode('a')
  await flush()
  let releaseOld
  queueHandler = async id => id === 'a'
    ? new Promise(resolve => { releaseOld = resolve })
    : { queue: [{ task_id: 'b-task', command: 'echo B' }] }
  const oldQueue = state.loadQueue(true)
  await flush()
  assert.equal(typeof releaseOld, 'function')
  state.selectNode('b')
  releaseOld({ queue: [{ task_id: 'a-task', command: 'echo A' }] })
  await oldQueue
  await flush()
  assert.equal(state.queue[0].task_id, 'b-task')
  assert.equal(state.queue[0].node_id, 'b')
  await state.loadNodes()
  assert.equal(state.queueNodeId, 'b', 'polling keeps the chosen node')
  availableNodes = [nodes[0]]
  queueHandler = async id => ({ queue: [{ task_id: id + '-task' }] })
  await state.loadNodes()
  await flush()
  assert.equal(state.queue[0].node_id, 'a', 'fall back to the first remaining node')
  availableNodes = []
  const requestCount = queueRequests.length
  await state.loadNodes()
  await flush()
  await state.loadQueue()
  assert.deepEqual(state.queue, [])
  assert.equal(queueRequests.length, requestCount, 'never query an aggregate queue')
  tasks.unmount()
  assert.equal(intervals.size, 0)
  console.log('Task controls: per-node cards, legacy metrics, timeout, batch snapshot, script and rerun checks passed')
} finally {
  globalThis.setInterval = original.setInterval; globalThis.clearInterval = original.clearInterval
  globalThis.window = original.window; globalThis.document = original.document; globalThis.localStorage = original.localStorage
}
