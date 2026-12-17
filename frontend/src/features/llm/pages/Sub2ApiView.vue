<script setup>
/**
 * 个人模型服务（sub2api）：
 *   - 首次进入由后端懒开通专属上游账户（准入由管理员单独授予）
 *   - 余额/额度、可用分组、个人 API Key 列表/创建/撤销
 *   - 浏览器只持有本人建模 Key，不接触上游 access token/专属密码
 */
import { computed, onMounted, ref } from 'vue'
import Icon from '../../../shared/ui/Icon.vue'
import Modal from '../../../shared/ui/Modal.vue'
import KeyUsageModal from '../components/KeyUsageModal.vue'
import UsageHistory from '../components/UsageHistory.vue'
import UsageSummary from '../components/UsageSummary.vue'
import WeeklyQuota from '../components/WeeklyQuota.vue'
import { getAccount, getKeys, createKey as postKey, deleteKey } from '../api'
import { auth, toast } from '../../../shared/store'
import { formatTime } from '../../../shared/format'

const account = ref(null)
const mapping = ref(null)
const groups = ref([])
const keys = ref([])
const loading = ref(false)
const conflict = ref(null)
const section = ref('keys')
const revision = ref(0)
const keyNames = computed(() => new Map(keys.value.map(key => [key.id, key.name])))

const createOpen = ref(false)
const createBusy = ref(false)
const createForm = ref({ name: '', group_id: '' })
const createdKey = ref(null)
const resultOpen = ref(false)
const usageOpen = ref(false)
const usageKey = ref(null)

function openUsage(key) {
  usageKey.value = key
  usageOpen.value = true
}

const enabled = computed(() => !!auth.user?.sub2api_enabled)
const groupName = (id) => groups.value.find(g => g.id === id)?.name || (id == null ? '默认分组' : `#${id}`)

function onDenied() {
  if (auth.user) auth.user.sub2api_enabled = false
}

async function load() {
  if (!enabled.value) return
  loading.value = true
  conflict.value = null
  try {
    const acc = await getAccount()
    account.value = acc.account
    mapping.value = acc.mapping
    groups.value = acc.groups || []
    revision.value++
    const data = await getKeys()
    keys.value = data.keys || []
  } catch (e) {
    if (e.status === 409) conflict.value = e.payload || { error: e.message }
    else if (e.status === 403) {
      auth.user.sub2api_enabled = false
      toast(e.message, 'error')
    } else toast(e.message, 'error')
  } finally {
    loading.value = false
  }
}

function openCreate() {
  createForm.value = { name: '', group_id: '' }
  createOpen.value = true
}

async function createKey() {
  if (!enabled.value) {
    toast('暂无创建密钥权限，请联系管理员开通共享LLM账号池准入。', 'error')
    return
  }
  const name = createForm.value.name.trim()
  if (!name) { toast('请填写密钥名称', 'error'); return }
  createBusy.value = true
  try {
    const data = await postKey({
      name,
      group_id: createForm.value.group_id || null,
    })
    createOpen.value = false
    createdKey.value = data.key
    resultOpen.value = true
    section.value = 'keys'
    await load()
  } catch (e) {
    if (e.status === 403) auth.user.sub2api_enabled = false
    toast(e.message, 'error')
  } finally {
    createBusy.value = false
  }
}

async function revokeKey(key) {
  if (!window.confirm(`确定撤销密钥 "${key.name}" 吗？撤销后立即失效。`)) return
  try {
    await deleteKey(key.id)
    toast('密钥已撤销', 'success')
    await load()
  } catch (e) {
    toast(e.message, 'error')
  }
}

async function copyKey() {
  await copyApiKey(createdKey.value)
}

async function copyApiKey(key) {
  try {
    await navigator.clipboard.writeText(key.key)
    toast('密钥已复制，界面保持隐藏', 'success')
  } catch {
    toast('复制失败，请手动选择文本', 'error')
  }
}

onMounted(() => { if (enabled.value) load() })
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h1 class="page-title">共享LLM账号池</h1>
        <div v-if="enabled && account" class="page-desc">全池统计范围：当前 Sub2API 实例的所有用户</div>
      </div>
      <div class="page-actions">
        <button v-if="enabled" class="btn btn-ghost" :disabled="loading" @click="load">
          <Icon name="refresh" :size="14" :class="{ spin: loading }" /> 刷新
        </button>
        <button class="btn btn-primary" @click="openCreate">
          <Icon name="plus" :size="14" /> 新建密钥
        </button>
      </div>
    </div>

    <div v-if="!enabled" class="card">
      <div class="card-body empty-state">
        <p>暂无模型服务准入权限，请联系管理员。</p>
      </div>
    </div>

    <div v-else-if="conflict" class="card">
      <div class="card-head">
        <span class="card-title">账户映射待管理员处理</span>
      </div>
      <div class="card-body">
        <p class="text-2">NeuOps 未静默接管上游账号。管理员可在「模型服务管理」中创建专属账户，或使用现有账户密码显式绑定。</p>
        <p class="text-3 small mono">{{ conflict.error }}</p>
      </div>
    </div>

    <template v-else>
      <WeeklyQuota v-if="account" :groups="groups" :revision="revision" @denied="onDenied" />
      <UsageSummary v-if="account" :revision="revision" @denied="onDenied" />
      <div class="tabs pool-tabs" role="group" aria-label="账户视图">
        <button v-for="(name, id) in { keys: '密钥管理', history: '调用记录', account: '账户信息' }"
                :key="id" class="tab" :aria-pressed="section === id" :class="{ active: section === id }"
                @click="section = id">{{ name }}</button>
      </div>
      <UsageHistory v-if="section === 'history' && account" :key-names="keyNames"
                    :revision="revision" @denied="onDenied" />
      <div class="stat-grid account-stats" v-if="section === 'account' && account">
        <div class="stat">
          <div class="stat-label">上游账户</div>
          <div class="stat-value mono account-email" :title="account.email">{{ account.email || '—' }}</div>
        </div>
        <div class="stat">
          <div class="stat-label">余额</div>
          <div class="stat-value account-balance"
               :title="`$${Number(account.balance || 0).toFixed(2)}`">
            ${{ Number(account.balance || 0).toFixed(2) }}
          </div>
        </div>
        <div class="stat">
          <div class="stat-label">并发额度</div>
          <div class="stat-value">{{ account.concurrency ?? 0 }}</div>
        </div>
        <div class="stat">
          <div class="stat-label">状态</div>
          <div class="stat-value">
            <span class="badge" :class="account.status === 'active' ? 'completed' : 'offline'">
              <span class="dot" />{{ account.status === 'active' ? '正常' : account.status || '未知' }}
            </span>
          </div>
        </div>
      </div>

      <div v-if="section === 'account' && account" class="card mt-16">
        <div class="card-head">
          <Icon name="server" :size="14" />
          <span class="card-title">账户信息</span>
          <span class="card-sub">专属账户；不包含 NeuOps 密码</span>
        </div>
        <div class="card-body">
          <div class="table-wrap">
            <table class="table">
              <tbody>
                <tr>
                  <td style="width:140px" class="text-3">上游用户名</td>
                  <td class="mono">{{ account.username || '—' }}</td>
                </tr>
                <tr>
                  <td class="text-3">可用分组</td>
                  <td>
                    <span v-for="g in groups" :key="g.id" class="badge neutral" style="margin-right:6px">
                      {{ g.name }} <span v-if="g.platform" class="text-3">· {{ g.platform }}</span>
                    </span>
                    <span v-if="!groups.length" class="text-3">默认分组/未配置</span>
                  </td>
                </tr>
                <tr>
                  <td class="text-3">映射状态</td>
                  <td>
                    <span class="badge" :class="mapping?.state === 'active' ? 'completed' : 'offline'">
                      {{ mapping?.state === 'active' ? '已开通' : mapping?.state || '未开通' }}
                    </span>
                    <span class="text-3 small mono" style="margin-left:8px">上游 #{{ mapping?.upstream_user_id }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="text-3 small mt-8 mb-8">
            撤销 NeuOps 准入只会阻断本系统访问，不会自动禁用上游账户或撤销已签发 Key；
            如需彻底停用，请管理员在上游侧禁用账户或撤销相应 Key。
          </p>
        </div>
      </div>

      <div v-if="section === 'keys'" class="card keys">
        <div class="card-head">
          <Icon name="key" :size="14" />
          <span class="card-title">我的 API Key</span>
          <span class="card-sub">{{ keys.length }}</span>
        </div>
        <div class="card-body flush">
          <div class="table-wrap">
            <table class="table">
              <thead>
                <tr>
                  <th>名称</th>
                  <th>Key</th>
                  <th>分组</th>
                  <th>状态</th>
                  <th>额度</th>
                  <th>创建时间</th>
                  <th style="text-align:right">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="!keys.length">
                  <td colspan="7" class="queue-empty">{{ loading ? '正在读取密钥…' : '暂无密钥' }}</td>
                </tr>
                <tr v-for="k in keys" :key="k.id">
                  <td data-label="名称" class="cell-main">{{ k.name }}</td>
                  <td data-label="Key" class="mono small">
                    <span>••••••••</span>
                    <button class="btn btn-ghost btn-sm" @click="copyApiKey(k)">复制</button>
                  </td>
                  <td data-label="分组" class="text-2">{{ groupName(k.group_id) }}</td>
                  <td data-label="状态">
                    <span class="badge" :class="k.status === 'active' ? 'completed' : 'offline'">
                      <span class="dot" />{{ k.status === 'active' ? '正常' : k.status }}
                    </span>
                  </td>
                  <td data-label="额度" class="mono small">
                    <span v-if="k.quota > 0">${{ Number(k.quota).toFixed(2) }}</span>
                    <span v-else>{{ k.quota === 0 ? '不限' : '—' }}</span>
                    <span class="text-2"> / 已用 ${{ Number(k.quota_used || 0).toFixed(2) }}</span>
                  </td>
                  <td data-label="创建时间" class="text-2 small mono">{{ formatTime(k.created_at) }}</td>
                  <td data-label="操作">
                    <div class="row" style="justify-content:flex-end">
                      <button class="btn btn-sm" @click="openUsage(k)">使用</button>
                      <button class="btn btn-danger btn-sm" @click="revokeKey(k)">撤销</button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </template>

    <Modal v-model="createOpen" title="新建 API Key">
      <div class="field">
        <label class="field-label">名称</label>
        <input v-model="createForm.name" class="input" placeholder="如 laptop" maxlength="100">
      </div>
      <div class="field">
        <label class="field-label">分组 <span class="field-hint">可选</span></label>
        <select v-model="createForm.group_id" class="select">
          <option value="">默认分组</option>
          <option v-for="g in groups" :key="g.id" :value="g.id">
            {{ g.name }} <template v-if="g.platform">· {{ g.platform }}</template>
          </option>
        </select>
      </div>
      <template #footer>
        <button class="btn" @click="createOpen = false">取消</button>
        <button class="btn btn-primary" :disabled="createBusy" @click="createKey">
          {{ createBusy ? '创建中…' : '创建' }}
        </button>
      </template>
    </Modal>

    <Modal v-model="resultOpen" title="密钥已创建">
      <p class="text-2" style="margin-top:0">密钥已创建，可复制保存或打开使用教程：</p>
      <div class="field">
        <input class="input mono" value="••••••••••••••••" readonly aria-label="密钥已隐藏">
      </div>
      <template #footer>
        <button class="btn" @click="resultOpen = false">关闭</button>
        <button class="btn" @click="resultOpen = false; openUsage(createdKey)">使用教程</button>
        <button class="btn btn-primary" @click="copyKey">复制 Key</button>
      </template>
    </Modal>
    <KeyUsageModal v-model="usageOpen" :api-key="usageKey" />
  </div>
</template>

<style scoped>
.page-head { flex-wrap: wrap; }
.pool-tabs { margin-bottom: 12px; flex-wrap: wrap; }
.pool-tabs .tab { padding-inline: 12px; }
.keys { container-type: inline-size; }
.keys .table td { overflow-wrap: anywhere; }
.keys .table td:nth-child(2), .keys .table td:nth-child(6) { white-space: nowrap; }
.keys .table th { letter-spacing: 0; }
.keys .table td:is(:first-child, :nth-child(3)) { min-width: 80px; }
@container (max-width: 820px) {
  .keys .table thead { display: none; }
  .keys .table tr { display: block; padding: 10px 14px; border-bottom: 1px solid var(--border); }
  .keys .table tr:last-child { border-bottom: none; }
  .keys .table td[data-label] {
    display: block;
    padding: 4px 0 4px 76px;
    text-align: right;
    border-bottom: none;
    position: relative;
    white-space: normal;
  }
  .keys .table td[data-label]::before {
    position: absolute;
    left: 0;
    top: 50%;
    transform: translateY(-50%);
    content: attr(data-label);
    color: var(--text-2);
    font: 13px var(--sans);
  }
}
.account-stats {
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 200px), 1fr));
}
.stat-grid > .stat { min-width: 0; }
.stat .account-email { font-size: 16px; overflow-wrap: anywhere; }
.stat .account-balance {
  font-size: 18px;
  line-height: 1.35;
  overflow-wrap: anywhere;
}
</style>
