<script setup>
/**
 * 报账列表：草稿/已提交、筛选、汇总、导出。
 *
 * 没有审批或财务审核流程。普通用户只看到自己的记录；管理员可以查看
 * 全体、按用户筛选和导出，但编辑/删除仍只允许记录本人。
 */
import { computed, onMounted, reactive, ref } from 'vue'
import Icon from '../../../shared/ui/Icon.vue'
import { listReimbursements, getSummary, downloadExport, exportPath } from '../api'
import { listUsers } from '../../users/api'
import { apiPath } from '../../../shared/api/http'
import { authRO, toast } from '../../../shared/store'
import { formatTime, safeFilename } from '../../../shared/format'

const user = computed(() => authRO.user)
const isAdmin = computed(() => user.value?.role === 'admin')

const filters = reactive({
  q: '',
  date_from: '',
  date_to: '',
  category: '',
  status: '',
  user_id: '',
})
const page = ref(1)
const pageSize = 20
const total = ref(0)
const rows = ref([])
const summary = ref({
  count: 0, total: '0.00', draft_total: '0.00', submitted_total: '0.00',
})
const groupBy = ref('month')
const groups = ref([])
const groupsLoading = ref(false)
const loading = ref(false)
const exporting = ref(false)
const userOptions = ref([])
let listSeq = 0
let summarySeq = 0
let searchTimer = null

function queryParams(includePage = true) {
  const params = new URLSearchParams()
  if (filters.q.trim()) params.set('q', filters.q.trim())
  if (filters.date_from) params.set('date_from', filters.date_from)
  if (filters.date_to) params.set('date_to', filters.date_to)
  if (filters.category.trim()) params.set('category', filters.category.trim())
  if (filters.status) params.set('status', filters.status)
  if (isAdmin.value && filters.user_id) params.set('user_id', filters.user_id)
  if (includePage) {
    params.set('page', String(page.value))
    params.set('page_size', String(pageSize))
  }
  return params
}

async function load() {
  const current = ++listSeq
  loading.value = true
  try {
    const data = await listReimbursements(queryParams())
    if (current !== listSeq) return
    rows.value = data.reimbursements || []
    total.value = data.total || 0
    summary.value = data.summary || summary.value
  } catch (e) {
    if (current === listSeq) toast(e.message, 'error')
  } finally {
    if (current === listSeq) loading.value = false
  }
  void loadGroups()
}

async function loadGroups() {
  const current = ++summarySeq
  groupsLoading.value = true
  try {
    const params = queryParams(false)
    params.set('group_by', groupBy.value)
    const data = await getSummary(params)
    if (current !== summarySeq) return
    groups.value = data.groups || []
  } catch (e) {
    if (current === summarySeq) toast(e.message, 'error')
  } finally {
    if (current === summarySeq) groupsLoading.value = false
  }
}

function applyFilter() {
  page.value = 1
  load()
}

function onSearch() {
  if (searchTimer) clearTimeout(searchTimer)
  searchTimer = setTimeout(applyFilter, 300)
}

function resetFilters() {
  Object.assign(filters, {
    q: '', date_from: '', date_to: '', category: '', status: '', user_id: '',
  })
  applyFilter()
}

function goPage(next) {
  const pages = Math.max(1, Math.ceil(total.value / pageSize))
  if (next < 1 || next > pages) return
  page.value = next
  load()
}

async function exportCsv() {
  exporting.value = true
  try {
    const response = await downloadExport('csv', queryParams(false))
    const blob = await response.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = safeFilename(`reimbursements-${new Date().toISOString().slice(0, 10)}.csv`)
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
    toast(`已导出 ${total.value} 条筛选结果`, 'success')
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    exporting.value = false
  }
}

async function loadUsers() {
  if (!isAdmin.value) return
  try {
    const data = await listUsers()
    userOptions.value = data.users || []
  } catch { userOptions.value = [] }
}

const pages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)))
const zipHref = computed(() => (
  apiPath(`${exportPath('zip')}?${queryParams(false)}`)
))
const statusLabel = status => status === 'submitted' ? '已提交' : '草稿'
const groupLabel = key => {
  if (groupBy.value === 'category') return key || '未分类'
  return key || '未填写日期'
}

onMounted(() => {
  loadUsers()
  load()
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h1 class="page-title">报账</h1>
        <div class="page-desc">记录费用、发票与支付凭证；仅草稿/已提交，不含审批</div>
      </div>
      <div class="page-actions">
        <button class="btn" :disabled="exporting" @click="exportCsv">
          <Icon name="download" :size="14" /> 导出 CSV
        </button>
        <a class="btn" :href="zipHref" target="_blank" rel="noopener">
          <Icon name="download" :size="14" /> 导出压缩包（含附件）
        </a>
        <router-link class="btn btn-primary" to="/reimbursements/new">
          <Icon name="plus" :size="14" /> 新建报账
        </router-link>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat">
        <div class="stat-label">筛选结果</div>
        <div class="stat-value">{{ summary.count }}<small> 条</small></div>
      </div>
      <div class="stat">
        <div class="stat-label">总金额 (CNY)</div>
        <div class="stat-value">¥{{ summary.total }}</div>
      </div>
      <div class="stat">
        <div class="stat-label">草稿金额</div>
        <div class="stat-value" style="color:var(--warning)">¥{{ summary.draft_total }}</div>
      </div>
      <div class="stat">
        <div class="stat-label">已提交金额</div>
        <div class="stat-value" style="color:var(--success)">¥{{ summary.submitted_total }}</div>
      </div>
    </div>

    <div class="card mt-16">
      <div class="card-head">
        <Icon name="search" :size="14" class="text-3" />
        <span class="card-title">筛选</span>
      </div>
      <div class="card-body">
        <div class="filter-grid">
          <div class="field">
            <label class="field-label">关键字</label>
            <input v-model="filters.q" class="input" placeholder="姓名、学号、项目组或标题"
                   @input="onSearch" @keyup.enter="applyFilter">
          </div>
          <div class="field">
            <label class="field-label">开始日期</label>
            <input v-model="filters.date_from" type="date" class="input"
                   @change="applyFilter">
          </div>
          <div class="field">
            <label class="field-label">结束日期</label>
            <input v-model="filters.date_to" type="date" class="input"
                   @change="applyFilter">
          </div>
          <div class="field">
            <label class="field-label">类别</label>
            <input v-model="filters.category" class="input" placeholder="如 差旅"
                   @change="applyFilter" @keyup.enter="applyFilter">
          </div>
          <div class="field">
            <label class="field-label">状态</label>
            <select v-model="filters.status" class="select" @change="applyFilter">
              <option value="">全部</option>
              <option value="draft">草稿</option>
              <option value="submitted">已提交</option>
            </select>
          </div>
          <div v-if="isAdmin" class="field">
            <label class="field-label">提交人</label>
            <select v-model="filters.user_id" class="select" @change="applyFilter">
              <option value="">全体用户</option>
              <option v-for="u in userOptions" :key="u.id" :value="u.id">
                {{ u.username }}
              </option>
            </select>
          </div>
          <div class="field filter-actions">
            <button class="btn" @click="resetFilters">重置</button>
            <button class="btn" :disabled="loading" @click="load">
              <Icon name="refresh" :size="14" :class="{ spin: loading }" /> 刷新
            </button>
          </div>
        </div>
      </div>
    </div>

    <div class="card mt-16">
      <div class="card-head">
        <span class="card-title">报账记录</span>
        <span class="card-sub">{{ total }} 条</span>
        <span class="grow" />
        <span class="text-3 small">汇总维度</span>
        <select v-model="groupBy" class="select" style="width:120px"
                @change="loadGroups">
          <option value="month">按月份</option>
          <option value="category">按类别</option>
        </select>
      </div>
      <div class="card-body flush">
        <div v-if="!rows.length" class="empty-state">
          <div class="icon">🧾</div>
          <p>{{ loading ? '加载中…' : '没有符合条件的报账记录' }}</p>
        </div>
        <div v-else class="table-wrap">
          <table class="data-table">
            <thead>
              <tr>
                <th>费用日期</th>
                <th>姓名 / 事项</th>
                <th>项目组</th>
                <th>类别</th>
                <th class="num">金额 (CNY)</th>
                <th>状态</th>
                <th>附件</th>
                <th v-if="isAdmin">提交人</th>
                <th>更新时间</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in rows" :key="row.id">
                <td class="mono">{{ row.expense_date || '—' }}</td>
                <td>
                  <div style="font-weight:600">{{ row.title || '（未填写事项）' }}</div>
                  <div class="text-3 small">{{ row.name || '（未填写姓名）' }} · {{ row.student_id || '未填写学号' }}</div>
                </td>
                <td>{{ row.project_group || '—' }}</td>
                <td>{{ row.category || '—' }}</td>
                <td class="num mono">{{ row.amount }}</td>
                <td>
                  <span class="badge" :class="row.status === 'submitted' ? 'online' : 'offline'">
                    <span class="dot" />{{ statusLabel(row.status) }}
                  </span>
                </td>
                <td class="mono">{{ row.attachment_count }}</td>
                <td v-if="isAdmin">{{ row.owner_username || '—' }}</td>
                <td class="text-3 small">{{ formatTime(row.updated_at) }}</td>
                <td class="row-actions">
                  <router-link class="btn btn-ghost btn-sm"
                               :to="{ name: 'reimbursement-detail', params: { id: row.id } }">
                    {{ row.can_edit ? '编辑' : '查看' }}
                  </router-link>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
      <div class="card-body pager">
        <span class="text-3 small">第 {{ page }} / {{ pages }} 页</span>
        <span class="grow" />
        <button class="btn btn-sm" :disabled="page <= 1" @click="goPage(page - 1)">上一页</button>
        <button class="btn btn-sm" :disabled="page >= pages" @click="goPage(page + 1)">下一页</button>
      </div>
    </div>

    <div class="card mt-16">
      <div class="card-head">
        <span class="card-title">{{ groupBy === 'month' ? '按月份汇总' : '按类别汇总' }}</span>
        <span class="grow" />
        <span v-if="groupsLoading" class="text-3 small">加载中…</span>
      </div>
      <div class="card-body flush">
        <div v-if="!groups.length" class="empty-state">
          <p class="text-3">当前筛选结果没有可汇总的数据</p>
        </div>
        <table v-else class="data-table">
          <thead>
            <tr>
              <th>{{ groupBy === 'month' ? '月份' : '类别' }}</th>
              <th class="num">笔数</th>
              <th class="num">草稿金额</th>
              <th class="num">已提交金额</th>
              <th class="num">合计</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="g in groups" :key="g.key || '(empty)'">
              <td>{{ groupLabel(g.key) }}</td>
              <td class="num mono">{{ g.count }}</td>
              <td class="num mono">{{ g.draft_total }}</td>
              <td class="num mono">{{ g.submitted_total }}</td>
              <td class="num mono" style="font-weight:600">{{ g.total }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>

<style scoped>
.filter-grid {
  display: grid;
  grid-template-columns: minmax(180px, 2fr) repeat(2, minmax(140px, 1fr))
    minmax(120px, 1fr) 120px 170px auto;
  gap: 12px;
  align-items: end;
}
.filter-actions { display: flex; gap: 8px; }
.table-wrap { overflow-x: auto; }
.data-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.data-table th, .data-table td {
  padding: 9px 12px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  vertical-align: middle;
}
.data-table th { color: var(--text-3); font-weight: 600; white-space: nowrap; }
.data-table .num { text-align: right; white-space: nowrap; }
.row-actions { text-align: right; white-space: nowrap; }
.pager { display: flex; align-items: center; gap: 8px; }
@media (max-width: 1100px) {
  .filter-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .filter-actions { grid-column: 1 / -1; }
}
</style>
