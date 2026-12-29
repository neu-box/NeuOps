<script setup>
/**
 * 节点管理（admin）：nodes.json 增删。
 */
import { computed, onMounted, ref } from 'vue'
import Icon from '../../../shared/ui/Icon.vue'
import Modal from '../../../shared/ui/Modal.vue'
import { getNodeConfig, getAllNodes, addNodeConfig, removeNodeConfig } from '../api'
import { toast } from '../../../shared/store'

import NodeSettings from '../components/NodeSettings.vue'
import { policies } from '../settings'

const selection = ref('')
const saving = ref(false)
const refreshId = ref(0)
const selected = computed(() => configNodes.value.find(n => n.name === selection.value) || configNodes.value[0])
const current = computed(() => selected.value && liveByName(selected.value.name))
const configNodes = ref([])
const liveNodes = ref([])
const loading = ref(false)

const addOpen = ref(false)
const form = ref({ name: '', host: '', port: '5000' })

async function load() {
  loading.value = true
  try {
    const [cfg, live] = await Promise.all([
      getNodeConfig(),
      // 管理页低频加载且管理员期望实时状态 → 主动并发刷新一次
      getAllNodes(true).catch(() => ({ nodes: [] })),
    ])
    configNodes.value = cfg.nodes || []
    liveNodes.value = live.nodes || []
    refreshId.value++
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    loading.value = false
  }
}

const liveByName = (name) => liveNodes.value.find(n => n.name === name)

async function addNode() {
  const name = form.value.name.trim()
  const host = form.value.host.trim()
  const port = parseInt(form.value.port, 10)
  if (!name) { toast('请输入节点名称', 'error'); return }
  if (!host) { toast('请输入 host', 'error'); return }
  if (isNaN(port) || port < 1 || port > 65535) { toast('端口必须在 1-65535 之间', 'error'); return }
  try {
    await addNodeConfig({ name, host, port })
    toast(`节点 "${name}" 已添加`, 'success')
    addOpen.value = false
    form.value = { name: '', host: '', port: '5000' }
    load()
  } catch (e) {
    toast(e.message, 'error')
  }
}

async function removeNode(node) {
  if (!window.confirm(`确定要删除节点 "${node.name}"（${node.host}:${node.port}）吗？`)) return
  try {
    await removeNodeConfig(node.name)
    toast(`节点 "${node.name}" 已删除`, 'success')
    load()
  } catch (e) {
    toast(e.message, 'error')
  }
}

const cards = computed(() => configNodes.value.map(n => {
  const live = liveByName(n.name)
  const settings = live?.settings
  const idle = settings?.idle
  return { ...n, live, policy: policies[settings?.policy]?.[0] || '—',
    timeout: !idle ? '—' : idle.enabled ? idle.timeout_seconds / 60 + ' 分钟' : '关闭',
    pool: settings?.protection }
}))
onMounted(load)
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h1 class="page-title">节点管理</h1>
        <div class="page-desc">{{ configNodes.length }} 个节点 · {{ liveNodes.filter(n => n.status === "online").length }} 个在线</div>
      </div>
      <div class="page-actions">
        <button class="btn btn-ghost" :disabled="loading || saving" @click="load">
          <Icon name="refresh" :size="14" :class="{ spin: loading }" /> 刷新
        </button>
        <button class="btn btn-primary" @click="addOpen = true">
          <Icon name="plus" :size="14" /> 添加节点
        </button>
      </div>
    </div>

    <div class="node-grid">
      <button class="card node" v-for="n in cards" :key="n.name" :disabled="saving"
              :class="{ selected: n.name === selected.name }" @click="selection = n.name">
        <div class="row"><Icon name="server"/><b class="grow ellipsis">{{ n.name }}</b>
          <span class="status-dot" :class="n.live?.status"></span>
          {{ n.live?.status === 'online' ? '在线' : '离线' }}</div>
        <template v-if="n.live?.status === 'online'">
          <div class="row"><span class="strip grow"><i v-for="i in n.live.total_devices" :key="i" :class="{free: i <= n.live.idle_devices}"></i></span>
            {{ n.live.idle_devices }} / {{ n.live.total_devices }} 卡空闲</div>
          <div class="row"><span class="grow">{{ n.policy }} · 回收 {{ n.timeout }}</span>
            <span v-if="n.pool?.pending.length" class="pending">{{ n.pool.pending.length }} 张待生效</span>
            <span v-else-if="n.pool">{{ n.pool.active.length }} 张保护卡</span>
          </div>
        </template>
        <span v-else class="mono">{{ n.host }}:{{ n.port }}</span>
      </button>
    </div>
    <div v-if="selected" class="card">
      <div class="card-head">
        <span class="card-title">{{ selected.name }} · 节点配置</span>
        <span class="card-sub">{{ selected.host }}:{{ selected.port }}　{{ current?.active_sandboxes ?? '—' }} 个沙盒</span>
        <span class="grow"></span>
        <button class="btn btn-danger btn-sm" :disabled="saving" @click="removeNode(selected)">
          <Icon name="trash" :size="13"/> 删除节点
        </button>
      </div>
      <NodeSettings v-if="current?.status === 'online'" :key="current.node_id + refreshId" :node="current"
                    @updated="current.settings = $event" @busy="saving = $event" />
      <div v-else class="empty-state">节点离线，暂时无法配置</div>
    </div>
    <div v-else class="empty-state">{{ loading ? '正在加载…' : '尚未添加节点' }}</div>

    <Modal v-model="addOpen" title="添加节点">
      <div class="field">
        <label class="field-label">名称</label>
        <input v-model="form.name" class="input" placeholder="gpu-01"
               autocomplete="off" @keydown.enter="addNode">
      </div>
      <div class="input-row">
        <div class="field grow">
          <label class="field-label">Host</label>
          <input v-model="form.host" class="input mono" placeholder="192.168.1.10"
                 autocomplete="off" @keydown.enter="addNode">
        </div>
        <div class="field" style="width:110px">
          <label class="field-label">端口</label>
          <input v-model="form.port" type="number" class="input mono"
                 @keydown.enter="addNode">
        </div>
      </div>
      <p class="text-3 small">worker 需在该地址监听 HTTP API（默认 5000）。</p>
      <template #footer>
        <button class="btn" @click="addOpen = false">取消</button>
        <button class="btn btn-primary" @click="addNode">添加</button>
      </template>
    </Modal>
  </div>
</template>

<style scoped>
.node-grid{display:grid;gap:14px;grid-template-columns:repeat(3,minmax(0,1fr));margin-bottom:18px}
.node-grid .node{margin:0;color:var(--text-2);padding:17px 18px;display:flex;flex-direction:column;gap:16px;font:13px var(--sans);cursor:pointer;text-align:left}
.node:hover,.node.selected{border-color:var(--accent)}
.node.selected{background:var(--accent-soft)}
.node b{font-size:16px;color:var(--text)}
.strip{display:flex;gap:3px;margin-right:8px}
.strip i{height:8px;background:var(--border-strong);flex:1;border-radius:2px}
.strip .free{background:var(--success)}
.pending{color:var(--warning)}
.card-head{flex-wrap:wrap}
@media(max-width:1140px){.node-grid{grid-template-columns:repeat(auto-fit,minmax(min(265px,100%),1fr))}}
</style>
