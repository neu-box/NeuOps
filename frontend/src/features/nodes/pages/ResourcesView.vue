<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import Icon from '../../../shared/ui/Icon.vue'
import { authRO, toast } from '../../../shared/store'
import { setPolling } from '../../../shared/composables/polling'
import { getAllNodes, listSandboxes } from '../api'
import { deleteTasks } from '../../tasks/api'
import NodeList from '../components/NodeList.vue'

const router = useRouter()
const user = computed(() => authRO.user)
const nodes = ref([])
const online = computed(() => nodes.value.filter(n => n.status === 'online'))
const autoRefresh = ref(true)
const busy = ref(false)
const error = ref('')
const expandedId = ref(null)
const sandboxes = ref([])
const sandboxError = ref('')
let request = 0

async function loadSandboxes() {
  const id = ++request
  if (!expandedId.value) return
  try {
    const data = await listSandboxes(expandedId.value)
    if (id !== request) return
    sandboxes.value = data.sandboxes || []
    sandboxError.value = ''
  } catch (e) {
    if (id !== request) return
    sandboxes.value = []
    sandboxError.value = e.message
  }
}

function toggleSandboxes(nodeId) {
  expandedId.value = expandedId.value === nodeId ? null : nodeId
  sandboxes.value = null
  sandboxError.value = ''
  return loadSandboxes()
}

async function releaseSandbox({ nodeId, name }) {
  try {
    const data = await deleteTasks({ node_id: nodeId, task_ids: [name] })
    toast(data?.message || `沙盒 ${name} 已销毁`, 'success')
    await loadSandboxes()
  } catch (e) {
    toast(e.message, 'error')
  }
}

async function refresh(live = false) {
  if (busy.value) return
  busy.value = true
  try {
    const data = await getAllNodes(live)
    nodes.value = data.nodes || []
    error.value = ''
    if (!online.value.some(n => n.node_id === expandedId.value)) expandedId.value = null
    if (expandedId.value) await loadSandboxes()
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

let stopPolling
onMounted(() => {
  refresh(true)
  // 轮询复用 Master 心跳缓存，手动刷新才主动查询所有 Worker。
  stopPolling = setPolling(() => autoRefresh.value && refresh(), 5000)
})
onBeforeUnmount(() => stopPolling?.())
</script>

<template>
  <div>
    <div class="page-head">
      <h1 class="page-title">资源状态</h1>
      <span class="card-sub">{{ online.length }} / {{ nodes.length }} 节点在线</span>
      <div class="page-actions">
        <label class="row small text-2"><input type="checkbox" v-model="autoRefresh">自动刷新（5 秒）</label>
        <button class="btn btn-ghost" :disabled="busy" @click="refresh(true)">
          <Icon name="refresh" :size="14" /> 刷新
        </button>
        <RouterLink v-if="user?.role === 'admin'" class="btn" :to="{ name: 'admin-nodes' }">节点管理</RouterLink>
      </div>
    </div>
    <p v-if="error" class="mb-8" role="alert">刷新失败，当前数据可能已过期。{{ error }}</p>
    <div v-if="!nodes.length && !error" class="empty-state">{{ busy ? '正在加载节点…' : '暂无节点，请联系管理员配置' }}</div>
    <NodeList :nodes="nodes" :selected-id="expandedId" :sandboxes="sandboxes" :sandbox-error="sandboxError"
              :my-username="user?.username" :is-admin="user?.role === 'admin'"
              @sandboxes="toggleSandboxes" @release="releaseSandbox"
              @submit="id => router.push({ name: 'tasks', query: { submit: id } })" />
  </div>
</template>

<style scoped>
.page-head, .page-actions { flex-wrap: wrap; }
[role="alert"] { color: var(--warning); }
</style>
