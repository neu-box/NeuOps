/** Exercise actual Vue setup/watch/lifecycle code with mocked network and time. */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import * as utils from '../src/shared/format.js'
import * as timing from '../src/features/tasks/timing.js'
import * as polling from '../src/shared/composables/polling.js'

const intervals = new Map()
let intervalId = 0
const originalInterval = globalThis.setInterval
const originalClear = globalThis.clearInterval
globalThis.setInterval = callback => { intervals.set(++intervalId, callback); return intervalId }
globalThis.clearInterval = id => intervals.delete(id)
globalThis.document = { hidden: false, addEventListener() {}, removeEventListener() {} }
globalThis.requestAnimationFrame = callback => callback()

const renderer = Vue.createRenderer({
  createComment: () => ({}), createText: () => ({}), createElement: () => ({}),
  insert() {}, remove() {}, setText() {}, setElementText() {}, patchProp() {},
  parentNode: () => null, nextSibling: () => null,
})
async function flush() {
  await Vue.nextTick()
  await new Promise(resolve => setImmediate(resolve))
  await Vue.nextTick()
}
async function tick() {
  for (const callback of [...intervals.values()]) callback()
  await flush()
}
function mount(relativePath, props, api, route) {
  const { descriptor } = parse(readFileSync(new URL(relativePath, import.meta.url), 'utf8'))
  const compiled = compileScript(descriptor, { id: 'test-log' })
  const dependencies = Object.entries(compiled.imports).map(([name, binding]) => {
    let value
    if (binding.source === 'vue') value = Vue[binding.imported]
    else if (binding.source === 'vue-router') {
      value = binding.imported === 'useRoute' ? () => route : () => ({ push() {} })
    } else if (binding.source === '../api') {
      value = {
        getTaskLogText: (taskId, nodeId, onProgress, signal, offset = 0) =>
          api.getTextWithProgress(
            `/tasks/${taskId}/log?node_id=${nodeId}&raw=1&offset=${offset}`,
            onProgress, signal),
        getTask: async (taskId, nodeId) => api.get(
          `/tasks/${taskId}?node_id=${nodeId}`),
      }[binding.imported]
    } else if (binding.source === '../../nodes/api') {
      value = { getAllNodes: async () => api.post('/nodes/get_all_nodes', {}) }[binding.imported]
    } else if (binding.source === '../../../shared/format') {
      value = utils[binding.imported]
    } else if (binding.source === '../timing') {
      value = timing[binding.imported]
    } else if (binding.source === '../../../shared/composables/polling') {
      value = polling[binding.imported]
    } else if (binding.source === '../../../shared/store') {
      value = () => {}
    } else value = { render: () => null }
    return [name, value]
  })
  const code = compiled.content.replace(/^import .*$/gm, '').replace('export default', 'return')
  const component = new Function(...dependencies.map(([name]) => name), code)(
    ...dependencies.map(([, value]) => value))
  component.render = () => null
  let vm
  const app = renderer.createApp({ render: () => Vue.h(component, { ...props, ref: value => { vm = value } }) })
  app.mount({})
  return { state: () => vm.$.setupState, unmount: () => app.unmount() }
}
function network() {
  const calls = []
  let defer = false
  let status = 'running'
  return {
    calls,
    defer: () => { defer = true },
    finish: () => { status = 'completed' },
    api: {
      post: async () => ({ nodes: [{ node_id: 'node-a', name: 'Node A' }] }),
      get: async path => ({ task_id: path.split('/')[2].split('?')[0], status }),
      getTextWithProgress: (path, progress, signal) => {
        calls.push({ path, signal })
        if (!defer) return Promise.resolve(path.includes('offset=6') ? ' next' : '日志')
        defer = false
        return new Promise((resolve, reject) => {
          signal.addEventListener('abort', () => reject(new DOMException('cancelled', 'AbortError')), { once: true })
        })
      },
    },
  }
}

try {
  // Queue metadata replacements/status transitions must not reload logs by default.
  const panelNetwork = network()
  const props = Vue.reactive({ task: { task_id: 'a', status: 'running' }, nodeId: 'node-a' })
  let panel = mount('../src/features/tasks/components/TaskLog.vue', props, panelNetwork.api)
  await flush()
  assert.equal(panel.state().autoRefresh, false)
  assert.equal(panelNetwork.calls.length, 1)
  props.task = { ...props.task, cpu: 20 }
  await flush()
  props.task = { ...props.task, status: 'completed' }
  await flush()
  await tick()
  assert.equal(panelNetwork.calls.length, 1)
  props.task = { ...props.task, status: 'running' }
  await flush()
  panel.state().autoRefresh = true
  await tick()
  assert.equal(panelNetwork.calls.length, 2)
  assert.match(panelNetwork.calls[1].path, /offset=6$/, 'offset is UTF-8 bytes')
  assert.equal(panel.state().logText, '日志 next')
  panel.state().autoRefresh = false
  await tick()
  assert.equal(panelNetwork.calls.length, 2)
  await panel.state().load()
  assert.equal(panelNetwork.calls.length, 3)
  panelNetwork.defer()
  panel.state().autoRefresh = true
  await tick()
  await tick()
  assert.equal(panelNetwork.calls.length, 4, 'large log requests must not overlap')
  props.task = { task_id: 'b', status: 'running' }
  await flush()
  assert.equal(panelNetwork.calls[3].signal.aborted, true)
  assert.equal(panel.state().autoRefresh, false)
  assert.equal(panelNetwork.calls.length, 5)
  panel.unmount()
  assert.equal(intervals.size, 0)
  panel = mount('../src/features/tasks/components/TaskLog.vue', props, panelNetwork.api)
  await flush()
  assert.equal(panel.state().autoRefresh, false)
  panel.unmount()

  // Full-page logs reset on entry/route reuse and refresh only after opt-in.
  const pageNetwork = network()
  const route = Vue.reactive({ params: { nodeId: 'node-a', taskId: 'a' } })
  let page = mount('../src/features/tasks/pages/TaskLogView.vue', {}, pageNetwork.api, route)
  await flush()
  assert.equal(page.state().autoRefresh, false)
  await tick()
  assert.equal(pageNetwork.calls.length, 1)
  page.state().autoRefresh = true
  await tick()
  assert.equal(pageNetwork.calls.length, 2)
  page.state().autoRefresh = false
  await tick()
  assert.equal(pageNetwork.calls.length, 2)
  await page.state().refresh()
  assert.equal(pageNetwork.calls.length, 3)
  pageNetwork.defer()
  page.state().autoRefresh = true
  await tick()
  await tick()
  assert.equal(pageNetwork.calls.length, 4)
  route.params.taskId = 'b'
  await flush()
  assert.equal(pageNetwork.calls[3].signal.aborted, true)
  assert.equal(page.state().autoRefresh, false)
  assert.equal(pageNetwork.calls.length, 5)
  assert.match(pageNetwork.calls.at(-1).path, /\/tasks\/b\/log/)
  page.state().autoRefresh = true
  pageNetwork.finish()
  await tick()
  const finishedCount = pageNetwork.calls.length
  await tick()
  assert.equal(pageNetwork.calls.length, finishedCount, 'finished tasks must stop polling')
  page.unmount()
  assert.equal(intervals.size, 0)
  page = mount('../src/features/tasks/pages/TaskLogView.vue', {}, pageNetwork.api, route)
  await flush()
  assert.equal(page.state().autoRefresh, false)
  page.unmount()
  // Unchecking must also stop an in-flight automatic large-log download.
  for (const path of ['../src/features/tasks/components/TaskLog.vue', '../src/features/tasks/pages/TaskLogView.vue']) {
    const net = network()
    const props = Vue.reactive({ task: { task_id: 'a', status: 'running' }, nodeId: 'node-a' })
    const route = Vue.reactive({ params: { nodeId: 'node-a', taskId: 'a' } })
    const view = mount(path, props, net.api, route)
    await flush()
    net.defer()
    view.state().autoRefresh = true
    await tick()
    assert.equal(net.calls.length, 2)
    view.state().autoRefresh = false
    await flush()
    assert.equal(net.calls[1].signal.aborted, true)
    await tick()
    assert.equal(net.calls.length, 2)
    view.unmount()
    assert.equal(intervals.size, 0)
  }
  console.log('Log refresh: opt-in, metadata updates, request overlap, navigation and re-entry checks passed')
} finally {
  globalThis.setInterval = originalInterval
  globalThis.clearInterval = originalClear
}
