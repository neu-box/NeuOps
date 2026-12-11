/**
 * api.js 冒烟测试（node 直接跑，无依赖）：
 *   node web/test/api.test.mjs
 *
 * 关键回归：POST/PUT/DELETE 的 JSON body 必须随 fetch 发出
 * Content-Type: application/json（曾因写到源对象而非 init.headers
 * 导致 Flask 收不到请求体，登录/注册全部失败）。
 */
import assert from 'node:assert'
import { api } from '../src/shared/api/http.js'

const calls = []
globalThis.fetch = async (path, init) => {
  calls.push({ path, init })
  return new Response(JSON.stringify({ ok: true }), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

// ── POST JSON ────────────────────────────────────────────────
await api.post('/auth/login', { username: 'u', password: 'p' })
let c = calls.at(-1)
assert.equal(c.path, '/api/auth/login')
assert.equal(c.init.headers['Content-Type'], 'application/json')
assert.equal(c.init.body, JSON.stringify({ username: 'u', password: 'p' }))

// ── PUT JSON ─────────────────────────────────────────────────
await api.put('/auth/password', { old_password: 'a', new_password: 'b' })
c = calls.at(-1)
assert.equal(c.init.headers['Content-Type'], 'application/json')

// ── DELETE 带 body ───────────────────────────────────────────
await api.delete('/tasks', { node_id: 'n1', task_ids: ['t1'] })
c = calls.at(-1)
assert.equal(c.init.method, 'DELETE')
assert.equal(c.init.headers['Content-Type'], 'application/json')

// ── GET 无 body：不加 Content-Type ───────────────────────────
await api.get('/auth/me')
c = calls.at(-1)
assert.equal(c.path, '/api/auth/me')
assert.equal(c.init.headers['Content-Type'], undefined)

// ── FormData：不覆盖浏览器自带的 multipart Content-Type ──────
const fd = new FormData()
fd.append('file', new Blob(['x']), 'a.txt')
await api.post('/reimbursements/r1/attachments', fd)
c = calls.at(-1)
assert.equal(c.init.body, fd)
assert.equal(c.init.headers['Content-Type'], undefined)

// ── 超时：路由守卫不能因 /auth/me 无响应而永久白屏 ──────────
globalThis.fetch = (_path, init) => new Promise((_resolve, reject) => {
  init.signal.addEventListener('abort', () => {
    reject(new DOMException('aborted', 'AbortError'))
  }, { once: true })
})
await assert.rejects(
  api.get('/auth/me', { timeout: 10 }),
  error => error.status === 0 && error.message === '请求超时',
)

// ── 收到响应头后，响应体卡住也必须超时 ─────────────────────
globalThis.fetch = async (_path, init) => ({
  status: 200,
  ok: true,
  json: () => new Promise((_resolve, reject) => {
    init.signal.addEventListener('abort', () => {
      reject(new DOMException('aborted', 'AbortError'))
    }, { once: true })
  }),
})
await assert.rejects(
  api.get('/auth/me', { timeout: 10 }),
  error => error.status === 0 && error.message === '请求超时',
)

// ── 已带 /api 前缀不重复添加；绝对 URL 不改写 ───────────────
globalThis.fetch = async (path, init) => {
  calls.push({ path, init })
  return new Response(JSON.stringify({ ok: true }), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  })
}
await api.get('/api/tasks?node_id=n1')
assert.equal(calls.at(-1).path, '/api/tasks?node_id=n1')
await api.get('https://sub2api.example/v1/models')
assert.equal(calls.at(-1).path, 'https://sub2api.example/v1/models')

// Aborting a large log request must settle its promise, not leave a pending
// load that prevents the viewer from fetching a different task.
const xhrs = []
globalThis.XMLHttpRequest = class {
  constructor() { xhrs.push(this) }
  open() {}
  send() {}
  abort() { this.onabort?.(); this.onloadend?.() }
}
const controller = new AbortController()
const pendingLog = api.getTextWithProgress('/tasks/t/log', null, controller.signal)
const rejection = assert.rejects(pendingLog, error => error.name === 'AbortError')
controller.abort()
await rejection
const count = xhrs.length
await assert.rejects(
  api.getTextWithProgress('/tasks/t/log', null, controller.signal),
  error => error.name === 'AbortError',
)
assert.equal(xhrs.length, count, 'an aborted signal must not start a request')

console.log('api.js smoke: all assertions passed')
