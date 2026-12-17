<script setup>
/**
 * 管理员模型服务管理：
 *   - 连接/断开 sub2api 管理员会话（凭据只提交后端，不返回 token）
 *   - 上游用户状态、余额、分组设置
 *   - 本地映射冲突的显式处理（创建专属账户/绑定现有账户）
 * 低频的渠道、上游账号授权、复杂统计仍在原 sub2api 后台完成。
 */
import { computed, onMounted, ref } from 'vue'
import Icon from '../../../shared/ui/Icon.vue'
import Modal from '../../../shared/ui/Modal.vue'
import Drawer from '../../../shared/ui/Drawer.vue'
import UsageHistory from '../components/UsageHistory.vue'
import UsageSummary from '../components/UsageSummary.vue'
import WeeklyQuota from '../components/WeeklyQuota.vue'
import {
  adminGetService, adminSaveService, adminGetConnection, adminConnect,
  adminDisconnect, adminListUsers, adminListGroups, adminListLinks,
  adminUpdateUser, adminResolveLink, adminBindLink, adminDeleteLink,
} from '../api'
import { auth, toast } from '../../../shared/store'
import { formatTime } from '../../../shared/format'

const connection = ref(null)
const service = ref(null)
const serviceForm = ref({ base_url: '' })
const serviceBusy = ref(false)
const users = ref([])
const groups = ref([])
const links = ref([])
const total = ref(0)
const page = ref(1)
const search = ref('')
const loading = ref(false)
const usageTarget = ref(null)
const usageRevision = ref(0)
const quotaRevision = ref(0)

function openUsage(id, label) {
  if (!Number.isSafeInteger(id) || id <= 0) return
  usageTarget.value = { id, label }
}

function closeUsage() {
  usageTarget.value = null
}

const connectForm = ref({ email: '', password: '' })
const connectBusy = ref(false)

const editOpen = ref(false)
const editTarget = ref(null)
const editBusy = ref(false)
const editForm = ref({ status: 'active', balance: 0, allowed_groups: [] })

const bindOpen = ref(false)
const bindTarget = ref(null)
const bindBusy = ref(false)
const bindForm = ref({ upstream_user_id: '', email: '', password: '' })

const connected = computed(() => !!connection.value?.connected)
const pages = computed(() => Math.max(1, Math.ceil(total.value / 20)))
const groupName = (id) => groups.value.find(g => g.id === id)?.name || `#${id}`
const localNames = computed(() => new Map(
  links.value.map(link => [link.local_user_id, link.local_username]),
))

async function loadService() {
  try {
    const data = await adminGetService()
    service.value = data.service
    serviceForm.value.base_url = data.service?.base_url || ''
  } catch (e) {
    toast(e.message, 'error')
  }
}

async function saveService() {
  const baseUrl = serviceForm.value.base_url.trim()
  if (!baseUrl) { toast('请填写 sub2api 服务根地址', 'error'); return }
  serviceBusy.value = true
  try {
    const data = await adminSaveService(baseUrl)
    service.value = data.service
    serviceForm.value.base_url = data.service?.base_url || baseUrl
    if (data.service?.changed) {
      closeUsage()
      connection.value = { connected: false }
      users.value = []
      groups.value = []
      links.value = []
    }
    toast(data.message || '服务地址已保存', 'success')
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    serviceBusy.value = false
  }
}

async function loadConnection() {
  try {
    const data = await adminGetConnection()
    connection.value = data.connection
  } catch (e) {
    connection.value = { connected: false, error: e.message }
  }
}

async function load() {
  loading.value = true
  try {
    const query = new URLSearchParams({ page: page.value, page_size: 20 })
    if (search.value.trim()) query.set('search', search.value.trim())
    const [userData, groupData, linkData] = await Promise.all([
      adminListUsers(query),
      adminListGroups(),
      adminListLinks(),
    ])
    users.value = userData.items || []
    total.value = userData.total || 0
    groups.value = groupData.groups || []
    links.value = linkData.links || []
  } catch (e) {
    if (e.status === 503) connection.value = { connected: false, error: e.message }
    else toast(e.message, 'error')
  } finally {
    loading.value = false
  }
}

async function connect() {
  const f = connectForm.value
  if (!f.email.trim() || !f.password) { toast('请填写上游管理员邮箱和密码', 'error'); return }
  connectBusy.value = true
  try {
    const data = await adminConnect(f.email.trim(), f.password)
    connection.value = data.connection
    connectForm.value = { email: '', password: '' }
    toast('sub2api 管理员连接已建立', 'success')
    await load()
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    connectBusy.value = false
  }
}

async function disconnect() {
  if (!window.confirm('断开后 NeuOps 将停止管理 sub2api；上游账户和 Key 不会被删除。')) return
  try {
    await adminDisconnect()
    closeUsage()
    connection.value = { connected: false }
    users.value = []
    groups.value = []
    links.value = []
    toast('已断开 sub2api 管理员连接', 'success')
  } catch (e) {
    toast(e.message, 'error')
  }
}

function openEdit(u) {
  editTarget.value = u
  editForm.value = {
    status: u.status || 'active',
    balance: Number(u.balance || 0),
    allowed_groups: [...(u.allowed_groups || [])],
  }
  editOpen.value = true
}

function toggleGroup(groupId) {
  const list = editForm.value.allowed_groups
  const index = list.indexOf(groupId)
  if (index >= 0) list.splice(index, 1)
  else list.push(groupId)
}

async function saveEdit() {
  editBusy.value = true
  try {
    await adminUpdateUser(editTarget.value.id, {
      status: editForm.value.status,
      balance: Number(editForm.value.balance),
      allowed_groups: editForm.value.allowed_groups,
    })
    toast('上游用户已更新', 'success')
    editOpen.value = false
    await load()
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    editBusy.value = false
  }
}

async function toggleStatus(u) {
  const status = u.status === 'active' ? 'disabled' : 'active'
  try {
    await adminUpdateUser(u.id, { status })
    toast(status === 'active' ? '上游账户已启用' : '上游账户已禁用', 'success')
    await load()
  } catch (e) {
    toast(e.message, 'error')
  }
}

async function resolveConflict(link) {
  if (!window.confirm(`将为 ${link.local_username || link.local_user_id} 创建新的专属上游账户，是否继续？`)) return
  try {
    await adminResolveLink(link.local_user_id)
    toast('已创建专属账户并完成映射', 'success')
    await load()
  } catch (e) {
    toast(e.message, 'error')
  }
}

function openBind(link) {
  bindTarget.value = link
  bindForm.value = {
    upstream_user_id: String(link.upstream_user_id || ''),
    email: link.upstream_email || link.local_email || '',
    password: '',
  }
  bindOpen.value = true
}

async function bindExisting() {
  const f = bindForm.value
  if (!f.upstream_user_id || !f.email.trim() || !f.password) {
    toast('请填写上游用户 ID、邮箱和当前密码', 'error')
    return
  }
  bindBusy.value = true
  try {
    await adminBindLink(bindTarget.value.local_user_id, {
      upstream_user_id: parseInt(f.upstream_user_id, 10),
      email: f.email.trim(),
      password: f.password,
    })
    bindForm.value.password = ''
    bindOpen.value = false
    toast('已显式绑定现有上游账户（未修改其密码）', 'success')
    await load()
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    bindBusy.value = false
  }
}

async function unlink(link) {
  if (!window.confirm('解除映射只删除 NeuOps 本地关联，上游账户与 Key 不会被删除。')) return
  try {
    await adminDeleteLink(link.local_user_id)
    toast('映射已解除，上游账户未删除', 'success')
    await load()
  } catch (e) {
    toast(e.message, 'error')
  }
}

function doSearch() {
  page.value = 1
  load()
}

function changePage(delta) {
  const next = page.value + delta
  if (next < 1 || next > pages.value) return
  page.value = next
  load()
}

onMounted(async () => {
  await loadService()
  await loadConnection()
  if (connected.value) await load()
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h1 class="page-title">模型服务管理</h1>
        <div class="page-desc">sub2api 上游用户状态、额度、分组与连接配置</div>
      </div>
      <div class="page-actions">
        <RouterLink v-if="auth.user?.sub2api_enabled" class="btn btn-primary" to="/sub2api">共享LLM账号池</RouterLink>
        <RouterLink v-else class="btn btn-primary" to="/admin/users">为自己开启模型服务准入</RouterLink>
        <button class="btn btn-ghost" :disabled="!connected || loading" @click="quotaRevision++; load()">
          <Icon name="refresh" :size="14" :class="{ spin: loading }" /> 刷新
        </button>
        <button v-if="connected" class="btn btn-danger" @click="disconnect">断开连接</button>
      </div>
    </div>

    <WeeklyQuota v-if="connected" admin :groups="groups" :revision="quotaRevision" />
    <div class="card connection">
      <div class="card-head">
        <Icon name="server" :size="14" />
        <span class="card-title">连接配置</span>
        <span class="card-sub">管理员凭据只提交后端；浏览器不持有上游 token</span>
      </div>
      <div class="card-body">
        <div class="field">
          <label class="field-label">sub2api 服务根地址</label>
          <input v-model="serviceForm.base_url" class="input mono" type="url"
                 placeholder="http://sub2api-host:port">
          <p class="field-hint">
            只填写一个根地址；管理 API 自动派生为 <code>/api/v1</code>，客户端模型 API 派生为
            <code>/v1</code>。保存不要求先登录上游。
          </p>
          <p class="text-3 small">
            只填写一个服务根地址；保存后需重新连接，已有账户关联保留。
          </p>
          <button class="btn" :disabled="serviceBusy" @click="saveService">
            {{ serviceBusy ? '保存中…' : '保存服务地址' }}
          </button>
          <span v-if="service?.admin_base_url" class="text-3 small mono" style="margin-left:10px">
            管理：{{ service.admin_base_url }}
          </span>
        </div>
        <div v-if="connected" class="row wrap" style="gap:10px;margin-bottom:10px">
          <span class="badge completed"><span class="dot" />已连接</span>
          <span class="mono text-2">{{ connection.admin_email }}</span>
          <span class="text-3 small mono">{{ connection.base_url }}</span>
          <span v-if="connection.expires_at" class="text-3 small">token 到期：{{ formatTime(connection.expires_at) }}</span>
        </div>
        <div v-if="!connected" class="field">
          <label class="field-label">sub2api 管理员邮箱</label>
          <input v-model="connectForm.email" class="input mono" type="email"
                 placeholder="admin@example.invalid" autocomplete="username">
        </div>
        <div v-if="!connected" class="field">
          <label class="field-label">sub2api 管理员密码</label>
          <input v-model="connectForm.password" class="input" type="password"
                 placeholder="仅提交后端，不写入浏览器存储" autocomplete="current-password">
        </div>
        <div v-if="!connected && connection?.error" class="login-error" style="margin-bottom:10px">
          {{ connection.error }}
        </div>
        <button v-if="!connected" class="btn btn-primary" :disabled="connectBusy" @click="connect">
          {{ connectBusy ? '连接中…' : '连接 sub2api' }}
        </button>
        <p class="text-3 small mb-8">
          NeuOps 仅通过公开 HTTP 管理 API 操作；不访问上游数据库、不维护其进程。
          可用环境变量 <code>NEUOPS_SUB2API_ADMIN_EMAIL/PASSWORD</code> 引导首次连接，
          也可在此页面登录一次。
        </p>
      </div>
    </div>

    <template v-if="connected">
      <div class="card mt-16">
        <div class="card-head">
          <Icon name="users" :size="14" />
          <span class="card-title">sub2api 用户</span>
          <span class="card-sub">{{ total }}</span>
          <span class="grow" />
          <input v-model="search" class="input input-sm" style="width:220px"
                 placeholder="搜索邮箱/用户名，回车" @keyup.enter="doSearch">
          <button class="btn btn-ghost btn-sm" @click="doSearch">搜索</button>
        </div>
        <div class="card-body flush">
          <div class="table-wrap">
            <table class="table">
              <thead>
                <tr>
                  <th>上游用户</th>
                  <th>状态</th>
                  <th>余额</th>
                  <th>分组</th>
                  <th>NeuOps 映射</th>
                  <th style="text-align:right">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="!users.length">
                  <td colspan="6" class="queue-empty">暂无上游用户</td>
                </tr>
                <tr v-for="u in users" :key="u.id">
                  <td>
                    <button class="user-link" title="查看用量和调用记录"
                            @click="openUsage(u.id, u.email || u.username)">
                      {{ u.email || u.username || '#' + u.id }}
                    </button>
                    <div class="text-3 small mono">#{{ u.id }} · {{ u.username || '—' }}</div>
                  </td>
                  <td>
                    <span class="badge" :class="u.status === 'active' ? 'completed' : 'offline'">
                      <span class="dot" />{{ u.status }}
                    </span>
                  </td>
                  <td class="mono small">${{ Number(u.balance || 0).toFixed(2) }}</td>
                  <td class="text-3 small">
                    <span v-for="id in (u.allowed_groups || [])" :key="id"
                          class="badge neutral" style="margin-right:4px">{{ groupName(id) }}</span>
                    <span v-if="!(u.allowed_groups || []).length">默认</span>
                  </td>
                  <td class="text-3 small">
                    <span v-if="u.mapping?.state === 'active'" class="badge completed mapped-name"
                          :title="u.mapping.local_user_id">
                      {{ localNames.get(u.mapping.local_user_id) || '已绑定' }}
                    </span>
                    <span v-else-if="u.mapping?.state === 'conflict'" class="badge offline">冲突</span>
                    <span v-else>未绑定</span>
                  </td>
                  <td>
                    <div class="row" style="justify-content:flex-end;gap:6px">
                      <button class="btn btn-sm" @click="openUsage(u.id, u.email || u.username)">查看用量</button>
                      <button class="btn btn-ghost btn-sm" @click="openEdit(u)">额度/分组</button>
                      <button class="btn btn-sm" :class="u.status === 'active' ? 'btn-danger' : 'btn-primary'"
                              :disabled="u.role === 'admin'"
                              @click="toggleStatus(u)">
                        {{ u.status === 'active' ? '禁用' : '启用' }}
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
        <div class="card-body row" style="justify-content:space-between">
          <span class="text-3 small">第 {{ page }} / {{ pages }} 页</span>
          <div class="row" style="gap:6px">
            <button class="btn btn-sm" :disabled="page <= 1" @click="changePage(-1)">上一页</button>
            <button class="btn btn-sm" :disabled="page >= pages" @click="changePage(1)">下一页</button>
          </div>
        </div>
      </div>

      <div class="card mt-16">
        <div class="card-head">
          <Icon name="key" :size="14" />
          <span class="card-title">NeuOps 用户映射</span>
          <span class="card-sub">冲突需显式处理；普通用户只能管理自己的密钥</span>
        </div>
        <div class="card-body flush">
          <div class="table-wrap">
            <table class="table">
              <thead>
                <tr>
                  <th>NeuOps 用户</th>
                  <th>上游账户</th>
                  <th>状态</th>
                  <th>准入</th>
                  <th style="text-align:right">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="!links.length">
                  <td colspan="5" class="queue-empty">暂无映射</td>
                </tr>
                <tr v-for="link in links" :key="link.local_user_id">
                  <td>
                    <button v-if="link.state === 'active' && link.upstream_user_id"
                            class="user-link" title="查看用量和调用记录"
                            @click="openUsage(link.upstream_user_id, link.upstream_email)">
                      {{ link.local_username || link.local_user_id }}
                    </button>
                    <div v-else class="cell-main">{{ link.local_username || link.local_user_id }}</div>
                    <div class="text-3 small mono">{{ link.local_email || '无邮箱' }}</div>
                  </td>
                  <td class="text-3 small">
                    <div class="mono">{{ link.upstream_email }}</div>
                    <div class="mono">#{{ link.upstream_user_id || '—' }}</div>
                  </td>
                  <td>
                    <span class="badge" :class="link.state === 'active' ? 'completed' : 'offline'">
                      {{ link.state }}
                    </span>
                    <div v-if="link.conflict_detail" class="text-3 small">{{ link.conflict_detail }}</div>
                  </td>
                  <td>
                    <span class="badge" :class="link.local_sub2api_enabled ? 'completed' : 'neutral'">
                      {{ link.local_sub2api_enabled ? '准入' : '关闭' }}
                    </span>
                  </td>
                  <td>
                    <div class="row" style="justify-content:flex-end;gap:6px">
                      <button v-if="link.state === 'conflict'" class="btn btn-primary btn-sm"
                              @click="resolveConflict(link)">创建专属账户</button>
                      <button class="btn btn-ghost btn-sm" @click="openBind(link)">
                        {{ link.state === 'conflict' ? '绑定现有账户' : '重绑现有账户' }}
                      </button>
                      <button class="btn btn-danger btn-sm" @click="unlink(link)">解除映射</button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </template>

    <Drawer v-if="connected && usageTarget" :key="usageTarget.id" :model-value="true"
            title="用户用量" wide @update:model-value="closeUsage">
      <template #description>
        <div class="usage-identity">
          <span>{{ usageTarget.label }} · #{{ usageTarget.id }}</span>
          <button class="btn btn-ghost btn-icon" title="刷新用量" aria-label="刷新用量" @click="usageRevision++">
            <Icon name="refresh" :size="14" />
          </button>
        </div>
      </template>
      <UsageSummary :admin-user-id="usageTarget.id" :revision="usageRevision" @denied="closeUsage" />
      <UsageHistory :admin-user-id="usageTarget.id" :revision="usageRevision" @denied="closeUsage" />
    </Drawer>

    <Modal v-model="editOpen" title="上游用户额度/分组" wide>
      <p class="text-2" style="margin-top:0">
        {{ editTarget?.email }} <span class="text-3 mono">#{{ editTarget?.id }}</span>
      </p>
      <div class="field">
        <label class="field-label">状态</label>
        <select v-model="editForm.status" class="select">
          <option value="active">启用</option>
          <option value="disabled">禁用</option>
        </select>
      </div>
      <div class="field">
        <label class="field-label">余额（USD）</label>
        <input v-model="editForm.balance" type="number" min="0" step="0.01" class="input mono">
      </div>
      <div class="field">
        <label class="field-label">允许分组</label>
        <div class="row" style="flex-wrap:wrap;gap:10px">
          <label v-for="g in groups" :key="g.id" class="row" style="gap:6px;cursor:pointer">
            <input type="checkbox"
                   :checked="editForm.allowed_groups.includes(g.id)"
                   @change="toggleGroup(g.id)">
            <span class="small">{{ g.name }} <span class="text-3">· {{ g.platform }}</span></span>
          </label>
        </div>
      </div>
      <template #footer>
        <button class="btn" @click="editOpen = false">取消</button>
        <button class="btn btn-primary" :disabled="editBusy" @click="saveEdit">
          {{ editBusy ? '保存中…' : '保存' }}
        </button>
      </template>
    </Modal>

    <Modal v-model="bindOpen" title="显式绑定现有上游账户">
      <p class="text-2" style="margin-top:0">
        需要该上游账户当前密码，用于后端获取个人 token。NeuOps 不会修改密码。
      </p>
      <div class="field">
        <label class="field-label">上游用户 ID</label>
        <input v-model="bindForm.upstream_user_id" class="input mono" type="number" min="1">
      </div>
      <div class="field">
        <label class="field-label">上游邮箱</label>
        <input v-model="bindForm.email" class="input mono" type="email" autocomplete="off">
      </div>
      <div class="field">
        <label class="field-label">上游当前密码</label>
        <input v-model="bindForm.password" class="input" type="password" autocomplete="current-password">
      </div>
      <template #footer>
        <button class="btn" @click="bindForm.password = ''; bindOpen = false">取消</button>
        <button class="btn btn-primary" :disabled="bindBusy" @click="bindExisting">
          {{ bindBusy ? '验证并绑定…' : '验证并绑定' }}
        </button>
      </template>
    </Modal>
  </div>
</template>

<style scoped>
.page-head, .page-actions, .card-head { flex-wrap: wrap; }
.page-actions { max-width: 100%; }
.connection, .usage-identity { overflow-wrap: anywhere; }
.usage-identity { display: flex; align-items: center; gap: 6px; font-size: 13px; color: var(--text-2); }
.user-link {
  display: block;
  padding: 0;
  max-width: 240px;
  min-width: 110px;
  border: 0;
  background: transparent;
  color: var(--accent);
  text-align: left;
  font: inherit;
  font-weight: 500;
  overflow-wrap: anywhere;
  cursor: pointer;
}
.user-link:hover { text-decoration: underline; }
.table .btn { white-space: nowrap; }
.mapped-name { max-width: 130px; overflow-wrap: anywhere; white-space: normal; }
.table td:first-child { min-width: 150px; overflow-wrap: anywhere; }
.table td:last-child .row { flex-wrap: wrap; }
.table td:last-child { min-width: 132px; }
@media (max-width: 1250px) {
  .table th, .table td { padding-inline: 8px; }
  .table td:first-child { min-width: 140px; }
  .table td:last-child { min-width: 166px; }
  .mapped-name { max-width: 80px; }
}
@media (max-width: 760px) {
  .table td:first-child { position: sticky; left: 0; background: var(--surface); z-index: 1; }
  .user-link { max-width: 155px; }
}
</style>
