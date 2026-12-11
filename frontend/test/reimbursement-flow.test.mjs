/**
 * 报账前端真实 setup 行为测试：
 *  - 新建时一次选择多个文件，保存/提交只触发一次创建
 *  - 第一个附件成功、第二个失败时不假提交，保留草稿和失败队列
 *  - 重试复用 record.id，不重复创建，也不重复上传已成功文件
 *  - 路由切换释放 objectURL，旧请求结果不写入其他记录
 *  - 已提交记录补附件失败仍保持已提交
 *  - 列表的 ZIP 原生下载链接与筛选参数一致
 *  - 缩略图子组件的 scoped 样式确实命中同一条模板
 */
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse, compileScript, compileStyle, compileTemplate } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import * as utils from '../src/shared/format.js'
import * as uploadUtils from '../src/features/reimbursements/uploads.js'
import { apiPath } from '../src/shared/api/http.js'
import { useReimbursementEditor } from '../src/features/reimbursements/composables/useReimbursementEditor.js'

const originalCreate = URL.createObjectURL
const originalRevoke = URL.revokeObjectURL
const objectUrls = []
const revoked = []
URL.createObjectURL = () => {
  const url = `blob:test-${objectUrls.length + 1}`
  objectUrls.push(url)
  return url
}
URL.revokeObjectURL = url => revoked.push(url)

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

function mount(relativePath, { props = {}, route, api, store }) {
  const { descriptor } = parse(readFileSync(new URL(relativePath, import.meta.url), 'utf8'))
  const compiled = compileScript(descriptor, { id: 'test-reimbursement' })
  const dependencies = Object.entries(compiled.imports).map(([name, binding]) => {
    let value
    if (binding.source === 'vue') value = Vue[binding.imported]
    else if (binding.source === 'vue-router') {
      value = binding.imported === 'useRoute' ? () => route : () => api.router
    } else if (binding.source === '../../../shared/api/http') {
      value = { apiPath }[binding.imported]
    } else if (binding.source === '../api') {
      value = {
        listReimbursements: (query, options) => api.get(
          `/reimbursements?${query}`, options),
        getSummary: query => api.get(`/reimbursements/summary?${query}`),
        getReimbursement: (id, options) => api.get(
          `/reimbursements/${id}`, options),
        createReimbursement: (body, options) => api.post(
          '/reimbursements', body, options),
        updateReimbursement: (id, body, options) => api.put(
          `/reimbursements/${id}`, body, options),
        deleteReimbursement: id => api.delete(`/reimbursements/${id}`),
        uploadAttachment: (id, formData, options) => api.post(
          `/reimbursements/${id}/attachments`, formData, options),
        deleteAttachment: (id, attachmentId) => api.delete(
          `/reimbursements/${id}/attachments/${attachmentId}`),
        downloadExport: (format, query) => api.get(
          `/reimbursements/export.${format}?${query}`, { raw: true }),
        exportPath: format => `/reimbursements/export.${format}`,
      }[binding.imported]
    } else if (binding.source === '../composables/useReimbursementEditor') {
      value = useReimbursementEditor
    } else if (binding.source === '../../users/api') {
      value = { listUsers: () => api.get('/admin/users') }[binding.imported]
    } else if (binding.source === '../../../shared/format') {
      value = utils[binding.imported]
    } else if (binding.source === '../../../shared/store') {
      value = store[binding.imported]
    } else if (binding.source === '../uploads') {
      value = uploadUtils[binding.imported]
    } else value = { render: () => null }
    return [name, value]
  })
  const code = compiled.content
    .replace(/^import[\s\S]*?from\s+['"][^'"]+['"]\s*$/gm, '')
    .replace('export default', 'return')
  const component = new Function(...dependencies.map(([name]) => name), code)(
    ...dependencies.map(([, value]) => value))
  component.render = () => null
  let vm
  const app = renderer.createApp({
    render: () => Vue.h(component, {
      ...props,
      ref: value => { vm = value },
    }),
  })
  app.mount({})
  return { state: () => vm.$.setupState, unmount: () => app.unmount() }
}

function makeRouter(route) {
  const set = location => {
    route.name = location.name
    route.params = { ...(location.params || {}) }
  }
  return {
    replace: async location => { set(location); await Vue.nextTick() },
    push: async location => { set(location); await Vue.nextTick() },
  }
}

function makeStore(role = 'user') {
  const toasts = []
  return {
    toasts,
    authRO: { user: { id: 'u1', username: 'alice', role } },
    toast: (message, type) => toasts.push({ message, type }),
  }
}

function makeRecord(overrides = {}) {
  return {
    id: 'r1',
    status: 'draft',
    name: '',
    student_id: '',
    project_group: '',
    title: '',
    amount: '0.00',
    expense_date: '',
    category: '',
    invoice_number: '',
    note: '',
    attachments: overrides.status === 'submitted'
      ? [{ id: 'base-invoice', kind: 'invoice' }, { id: 'base-payment', kind: 'payment' }] : [],
    attachment_count: overrides.status === 'submitted' ? 2 : 0,
    can_edit: true,
    is_owner: true,
    owner_username: 'alice',
    created_at: 1,
    updated_at: 1,
    submitted_at: null,
    ...overrides,
  }
}

function makeFile(name, type = 'image/png', size = 4) {
  return new File([new Uint8Array(size).fill(1)], name, { type })
}

const limits = { max_file_bytes: 1024 * 1024, max_attachments: 6 }

function makeDetailApi(initialRecord, options = {}) {
  const state = {
    record: initialRecord ? makeRecord(initialRecord) : null,
    getCalls: [],
    createCalls: 0,
    createBodies: [],
    uploadCalls: [],
    uploadFiles: [],
    putCalls: [],
    failUploads: new Set(options.failUploads || []),
    deferredUpload: null,
    resolveUpload: null,
    records: new Map(options.records || []),
  }
  if (state.record) state.records.set(state.record.id, state.record)

  const api = {
    router: null,
    async get(path, opts) {
      state.getCalls.push({ path, opts })
      const id = path.split('/').pop()
      const found = state.records.get(id)
      if (!found) throw Object.assign(new Error('报账记录不存在'), { status: 404 })
      return { reimbursement: found, limits }
    },
    async post(path, body, opts) {
      if (path === '/reimbursements') {
        state.createCalls += 1
        state.createBodies.push(body)
        const created = makeRecord({
          id: 'new1',
          ...body,
          amount: body.amount || '0.00',
          attachments: [],
          attachment_count: 0,
        })
        state.record = created
        state.records.set(created.id, created)
        return { reimbursement: created, limits }
      }
      const match = /^\/reimbursements\/([^/]+)\/attachments$/.exec(path)
      if (!match) throw new Error(`unexpected POST ${path}`)
      const file = body.get('file')
      state.uploadCalls.push({ path, kind: body.get('kind'), file, opts })
      state.uploadFiles.push(file.name)
      if (state.failUploads.has(file.name)) {
        throw new Error('文件过大（单个文件最多 1MB）')
      }
      if (state.deferredUpload) {
        const pending = state.deferredUpload
        state.deferredUpload = null
        await new Promise(resolve => { state.resolveUpload = resolve })
        if (pending.reject) throw pending.error
      }
      const attachment = {
        id: `a${state.uploadCalls.length}`,
        kind: body.get('kind'),
        original_name: file.name,
        content_type: file.type,
        size_bytes: file.size,
        previewable: String(file.type).startsWith('image/'),
        file_url: `/api/reimbursements/${match[1]}/attachments/a/file`,
        download_url: `/api/reimbursements/${match[1]}/attachments/a/file?download=1`,
      }
      const record = state.records.get(match[1])
      record.attachments = [...(record.attachments || []), attachment]
      record.attachment_count = record.attachments.length
      return { attachment }
    },
    async put(path, body) {
      state.putCalls.push({ path, body })
      const id = path.split('/').pop()
      const record = state.records.get(id)
      Object.assign(record, body, { amount: body.amount || record.amount })
      return { reimbursement: record, limits }
    },
    async delete() { return { message: 'ok' } },
  }
  return { api, state }
}

try {
  // Submit validates both existing and queued materials; drafts remain optional.
  {
    const route = Vue.reactive({ name: 'reimbursement-new', params: {} })
    const store = makeStore()
    const { api, state } = makeDetailApi(null)
    api.router = makeRouter(route)
    const view = mount('../src/features/reimbursements/pages/ReimbursementDetailView.vue', { route, api, store })
    await flush()
    Object.assign(view.state().form, {
      name: '张三', title: '报账', amount: '12.50', expense_date: '2026-12-11', category: '交通',
    })
    await view.state().save('submitted')
    assert.match(view.state().errorMsg, /学号/)
    assert.equal(state.createCalls, 0)
    view.state().form.student_id = '001234567'
    await view.state().save('submitted')
    assert.match(view.state().errorMsg, /项目组/)
    assert.equal(state.createCalls, 0)
    view.state().form.project_group = 'infra组'
    await view.state().save('submitted')
    assert.match(view.state().errorMsg, /发票.*支付凭证.*行程单/)
    view.state().addFiles([makeFile('invoice.png')])
    view.state().uploadKind = 'payment'
    view.state().addFiles([makeFile('payment.png')])
    await view.state().save('submitted')
    assert.match(view.state().errorMsg, /行程单/)
    assert.equal(state.createCalls, 0)
    view.state().form.category = '差旅'
    await view.state().save('submitted')
    assert.match(view.state().errorMsg, /因公出差审批表/)
    view.state().uploadKind = 'travel_approval'
    view.state().addFiles([makeFile('审批表.doc', 'application/msword')])
    assert.equal(view.state().pending[2].kind, 'travel_approval')
    assert.equal(view.state().pending[2].previewable, false)
    await view.state().save('submitted')
    assert.equal(state.record.status, 'submitted')
    assert.equal(state.record.student_id, '001234567')
    assert.equal(state.record.project_group, 'infra组')
    assert.equal(state.createBodies[0].project_group, 'infra组')
    assert.deepEqual(state.uploadCalls.map(call => call.kind), ['invoice', 'payment', 'travel_approval'])
    view.unmount()
  }

  // ── 新建：多选 -> 一次提交；第一个成功第二个失败不假提交 ─────
  {
    const route = Vue.reactive({ name: 'reimbursement-new', params: {} })
    const store = makeStore()
    const { api, state } = makeDetailApi(null, { failUploads: ['second.png'] })
    api.router = makeRouter(route)
    const view = mount('../src/features/reimbursements/pages/ReimbursementDetailView.vue', { route, api, store })
    await flush()
    Object.assign(view.state().form, {
      name: '张三', student_id: '001234567', project_group: 'agent组', title: '会议差旅', amount: '12.50',
      expense_date: '2026-01-02',
    })
    view.state().addFiles([
      makeFile('first.png'),
      makeFile('second.png'),
    ])
    assert.equal(view.state().pending.length, 2)
    assert.ok(view.state().pending[0].previewUrl)
    assert.equal(view.state().pending[0].kind, 'invoice')
    view.state().pending[1].kind = 'payment'

    // Double click must not create twice.
    const first = view.state().save('submitted')
    const duplicate = view.state().save('submitted')
    await Promise.all([first, duplicate])

    assert.equal(state.createCalls, 1, 'one click must create exactly one record')
    assert.equal(state.createBodies[0].status, 'draft')
    assert.equal(state.uploadFiles.length, 2)
    assert.equal(state.uploadFiles[0], 'first.png')
    assert.equal(state.uploadFiles[1], 'second.png')
    assert.equal(state.record.status, 'draft', 'must not fake submitted')
    assert.equal(view.state().pending.length, 1)
    assert.equal(view.state().pending[0].name, 'second.png')
    assert.equal(view.state().pending[0].status, 'failed')
    assert.match(view.state().errorMsg, /已保存为草稿/)
    assert.match(view.state().errorMsg, /已上传 1 个附件/)
    assert.match(view.state().errorMsg, /文件过大/)
    assert.doesNotMatch(view.state().uploadNotice, /已提交/)
    assert.equal(route.name, 'reimbursement-detail')
    assert.equal(route.params.id, 'new1')
    assert.equal(state.getCalls.length, 0, 'replace must not reload/clear the queue')
    assert.ok(store.toasts.some(t => /上传失败/.test(t.message) && t.type === 'error'))
    assert.ok(!store.toasts.some(t => t.message === '已提交'))

    // Retry reuses record.id and only uploads the still-pending file.
    state.failUploads.clear()
    await view.state().save('submitted')
    assert.equal(state.createCalls, 1, 'retry must not POST another record')
    assert.deepEqual(state.uploadFiles, ['first.png', 'second.png', 'second.png'])
    assert.equal(state.record.status, 'submitted')
    assert.equal(state.putCalls.length, 2)
    assert.equal(state.putCalls[0].body.status, 'draft')
    assert.equal(state.putCalls[1].body.status, 'submitted')
    assert.equal(view.state().pending.length, 0)
    assert.match(view.state().uploadNotice, /已提交/)
    assert.ok(store.toasts.some(t => t.message === '已提交'))
    view.unmount()
  }

  // ── 删除待上传/清空/卸载时释放 objectURL ─────────────────────
  {
    const route = Vue.reactive({ name: 'reimbursement-new', params: {} })
    const store = makeStore()
    const { api } = makeDetailApi(null)
    api.router = makeRouter(route)
    const view = mount('../src/features/reimbursements/pages/ReimbursementDetailView.vue', { route, api, store })
    await flush()
    view.state().addFiles([makeFile('a.png'), makeFile('b.jpg', 'image/jpeg')])
    const firstUrl = view.state().pending[0].previewUrl
    view.state().removePending(view.state().pending[0])
    assert.ok(revoked.includes(firstUrl))
    assert.equal(view.state().pending.length, 1)
    const secondUrl = view.state().pending[0].previewUrl
    view.unmount()
    assert.ok(revoked.includes(secondUrl), 'unmount must release pending preview URLs')
  }

  // ── 路由切换：清空待上传，旧上传结果不能写入新记录 ───────────
  {
    const route = Vue.reactive({
      name: 'reimbursement-detail', params: { id: 'r1' },
    })
    const store = makeStore()
    const r2 = makeRecord({ id: 'r2', title: 'Other' })
    const { api, state } = makeDetailApi(makeRecord({ id: 'r1', status: 'submitted' }))
    state.records.set('r2', r2)
    api.router = makeRouter(route)
    const view = mount('../src/features/reimbursements/pages/ReimbursementDetailView.vue', { route, api, store })
    await flush()
    assert.equal(view.state().record.id, 'r1')
    Object.assign(view.state().form, {
      name: '张三', student_id: '001234567', project_group: 'agent组', title: '已提交记录', amount: '5.00',
      expense_date: '2026-01-03',
    })
    state.deferredUpload = { reject: false }
    view.state().addFiles([makeFile('late.png')])
    const saving = view.state().save('submitted')
    await flush()
    assert.equal(state.uploadCalls.length, 1, 'upload must be in flight')
    // Switch records while the old upload is unresolved.
    route.name = 'reimbursement-detail'
    route.params = { id: 'r2' }
    await flush()
    assert.equal(view.state().record.id, 'r2')
    assert.equal(view.state().pending.length, 0)
    state.resolveUpload()
    await saving
    await flush()
    assert.equal(view.state().record.id, 'r2')
    assert.equal(view.state().record.attachments.length, 0)
    view.unmount()
  }

  // ── 已提交记录批量补附件失败：状态保持已提交，重试不重复上传 ──
  {
    const route = Vue.reactive({
      name: 'reimbursement-detail', params: { id: 'r1' },
    })
    const store = makeStore()
    const { api, state } = makeDetailApi(makeRecord({ id: 'r1', status: 'submitted' }), {
      failUploads: ['payment.png'],
    })
    api.router = makeRouter(route)
    const view = mount('../src/features/reimbursements/pages/ReimbursementDetailView.vue', { route, api, store })
    await flush()
    Object.assign(view.state().form, {
      name: '张三', student_id: '001234567', project_group: 'agent组', title: '已提交补附件', amount: '8.00',
      expense_date: '2026-01-04',
    })
    view.state().addFiles([
      makeFile('invoice.png'),
      makeFile('payment.png'),
    ])
    view.state().pending[1].kind = 'payment'
    await view.state().save('submitted')
    assert.equal(state.record.status, 'submitted')
    assert.equal(state.putCalls.length, 0)
    assert.equal(state.uploadFiles.length, 2)
    assert.equal(view.state().pending.length, 1)
    assert.match(view.state().errorMsg, /状态仍为已提交/)
    assert.doesNotMatch(view.state().errorMsg, /未提交/)

    state.failUploads.clear()
    await view.state().save('submitted')
    assert.equal(state.uploadFiles.length, 3)
    assert.deepEqual(state.uploadFiles.slice(2), ['payment.png'])
    assert.equal(state.record.status, 'submitted')
    assert.equal(view.state().pending.length, 0)
    view.unmount()
  }

  // ── 列表 ZIP 链接是原生 href，筛选参数与列表一致 ─────────────
  {
    const route = Vue.reactive({ name: 'reimbursements', params: {} })
    const store = makeStore()
    const calls = []
    const api = {
      router: { replace: async () => {}, push: async () => {} },
      async get(path) {
        calls.push(path)
        if (path.startsWith('/reimbursements/summary')) return { groups: [] }
        if (path === '/admin/users') return { users: [] }
        return {
          reimbursements: [], total: 0,
          summary: { count: 0, total: '0.00', draft_total: '0.00', submitted_total: '0.00' },
        }
      },
    }
    const view = mount('../src/features/reimbursements/pages/ReimbursementsView.vue', { route, api, store })
    await flush()
    assert.equal(view.state().zipHref, apiPath('/reimbursements/export.zip?'))
    Object.assign(view.state().filters, {
      q: '会议', date_from: '2026-01-01', date_to: '2026-01-31',
      category: '差旅', status: 'submitted',
    })
    await flush()
    const href = view.state().zipHref
    assert.match(href, /^\/api\/reimbursements\/export\.zip\?/)
    assert.match(href, /q=%E4%BC%9A%E8%AE%AE/)
    assert.match(href, /date_from=2026-01-01/)
    assert.match(href, /status=submitted/)
    assert.doesNotMatch(href, /page=/)
    const listSource = readFileSync(
      new URL('../src/features/reimbursements/pages/ReimbursementsView.vue', import.meta.url), 'utf8')
    assert.match(listSource, /:href="zipHref"/)
    assert.match(listSource, /target="_blank"/)
    assert.match(listSource, /rel="noopener"/)
    assert.doesNotMatch(listSource, /:href="zipHref"[^>]*download/)
    view.unmount()
  }

  // ── 缩略图样式作用域：运行时 scopeId 与 scoped CSS 使用同一 id ────
  {
    const source = readFileSync(
      new URL('../src/features/reimbursements/components/ReimbursementAttachmentRow.vue', import.meta.url), 'utf8')
    const { descriptor } = parse(source, { filename: 'ReimbursementAttachmentRow.vue' })
    const id = 'data-v-attach48'
    const script = compileScript(descriptor, { id })
    const template = compileTemplate({
      source: descriptor.template.content,
      filename: 'ReimbursementAttachmentRow.vue',
      id,
      scoped: true,
      compilerOptions: { bindingMetadata: script.bindings },
    })
    assert.equal(template.errors.length, 0)
    const dependencies = Object.entries(script.imports).map(([name, binding]) => {
      let value
      if (binding.source === 'vue') value = Vue[binding.imported]
      else if (binding.source === '../../../shared/format') value = utils[binding.imported]
      else value = undefined
      return [name, value]
    })
    const scriptCode = script.content
      .replace(/^import[\s\S]*?from\s+['"][^'"]+['"]\s*$/gm, '')
      .replace('export default', 'return')
    const component = new Function(
      ...dependencies.map(([name]) => name), scriptCode)(
      ...dependencies.map(([, value]) => value))
    const renderCode = template.code
      .replace(/^import \{([^}]*)\} from "vue"/, (_, names) => (
        `const {${names.replace(/ as /g, ': ')}} = __vue`))
      .replace('export function render', 'return function render')
    component.render = new Function('__vue', renderCode)(Vue)
    component.__scopeId = id

    const elements = []
    const scopeCalls = []
    const scopeRenderer = Vue.createRenderer({
      createComment: () => ({}), createText: () => ({}),
      createElement: type => {
        const element = { type, props: {}, scopeId: '' }
        elements.push(element)
        return element
      },
      insert() {}, remove() {}, setText() {}, setElementText() {},
      patchProp(element, key, _previous, next) { element.props[key] = next },
      parentNode: () => null, nextSibling: () => null,
      setScopeId(element, scopeId) {
        element.scopeId = scopeId
        scopeCalls.push({ element, scopeId })
      },
    })
    const attachment = {
      previewable: true, original_name: '长文件名-发票.png',
      file_url: '/file', content_type: 'image/png', size_bytes: 4,
      download_url: '/download',
    }
    const app = scopeRenderer.createApp({
      render: () => Vue.h(component, {
        attachment, busy: false, canEdit: true,
      }),
    })
    app.mount({})
    const image = elements.find(element => element.type === 'img')
    assert.ok(image, 'thumbnail img must be rendered')
    assert.equal(image.props.class, 'attach-thumb')
    assert.equal(image.scopeId, id, 'runtime scope id must reach the img')
    assert.ok(scopeCalls.some(call => call.element === image && call.scopeId === id))
    app.unmount()

    const style = compileStyle({
      source: descriptor.styles[0].content,
      filename: 'ReimbursementAttachmentRow.vue',
      id,
      scoped: true,
    })
    assert.equal(style.errors.length, 0)
    assert.match(style.code, new RegExp(`\\.attach-thumb\\[${id}\\]`))
    assert.match(style.code, /width:\s*48px/)
    assert.match(style.code, /height:\s*48px/)
    assert.match(style.code, /max-width:\s*48px/)
    assert.match(style.code, /max-height:\s*48px/)
    assert.match(style.code, /object-fit:\s*contain/)
    const detail = readFileSync(
      new URL('../src/features/reimbursements/pages/ReimbursementDetailView.vue', import.meta.url), 'utf8')
    assert.match(detail, /ReimbursementAttachmentRow/)
    assert.doesNotMatch(detail, /defineComponent/)
    assert.doesNotMatch(detail, /\.attach-thumb\s*\{/)
  }

  console.log('Reimbursement flow: multi-file, retry, routing, scope and ZIP href checks passed')
} finally {
  URL.createObjectURL = originalCreate
  URL.revokeObjectURL = originalRevoke
}
