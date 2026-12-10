<script setup>
/**
 * 手动选择节点，把后端生成的固定 Codex 部署脚本提交到 NeuBox Worker。
 *
 * 安全边界：
 *  - 每次打开/再次部署都清空 node_id，绝不记忆或自动选第一台；
 *  - 只提交 key_id，真实 Key 由后端用当前用户 token 重新解析；
 *  - 浏览器不发送 script/env/目标路径/user_id。
 */
import { computed, ref, watch } from 'vue'
import Icon from './Icon.vue'
import Modal from './Modal.vue'
import { api } from '../api'
import { toast } from '../store'

const props = defineProps({
  modelValue: Boolean,
  apiKey: Object,
  baseUrl: { type: String, default: '' },
})
const emit = defineEmits(['update:modelValue'])

const nodes = ref([])
const credentials = ref([])
const nodeId = ref('')
const localBaseUrl = ref('')
const loading = ref(false)
const submitting = ref(false)
const loadError = ref('')
const submitError = ref('')
const result = ref(null)

const selectedNode = computed(() =>
  nodes.value.find(node => node.node_id === nodeId.value) || null)
const selectedCredential = computed(() => {
  const node = selectedNode.value
  if (!node) return null
  return credentials.value.find(item => item.node_name === node.name) || null
})
const selectedOnline = computed(() => selectedNode.value?.status === 'online')
const baseUrlValid = computed(() => {
  try {
    const parsed = new URL(localBaseUrl.value.trim())
    return (parsed.protocol === 'http:' || parsed.protocol === 'https:') &&
      !!parsed.hostname && !parsed.username && !parsed.password
  } catch {
    return false
  }
})
const selectedRoot = computed(() =>
  (selectedCredential.value?.username || '').toLowerCase() === 'root')
const canSubmit = computed(() =>
  !!selectedNode.value && selectedOnline.value && baseUrlValid.value &&
  !!selectedCredential.value && !selectedRoot.value && !submitting.value)

function credentialFor(node) {
  return credentials.value.find(item => item.node_name === node.name) || null
}

function resetSelection() {
  nodeId.value = ''
  result.value = null
  submitError.value = ''
  localBaseUrl.value = props.baseUrl || ''
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const [nodeData, credData] = await Promise.all([
      api.post('/nodes/get_all_nodes', { refresh: true }),
      api.get('/auth/credentials'),
    ])
    nodes.value = nodeData.nodes || []
    credentials.value = credData.credentials || []
  } catch (error) {
    loadError.value = error.message
  } finally {
    loading.value = false
  }
}

function openSession() {
  resetSelection()
  load()
}

async function again() {
  resetSelection()
  await load()
}

async function submit() {
  if (!nodeId.value) { toast('必须手动选择一个节点', 'error'); return }
  if (!selectedOnline.value) { toast('所选节点不在线', 'error'); return }
  const cred = selectedCredential.value
  if (!cred) {
    toast('该节点没有你的节点凭据，请先在设置中保存节点 Linux 用户', 'error')
    return
  }
  if (selectedRoot.value) {
    toast('不允许以 root 节点用户部署', 'error')
    return
  }
  if (!baseUrlValid.value) {
    toast('请填写完整、合法的 API Base URL', 'error')
    return
  }

  const node = selectedNode.value
  const confirmed = window.confirm(
    `确认向节点部署 Codex 配置？\n\n` +
    `节点：${node.name} (${node.ip}:${node.port})\n` +
    `节点用户：${cred.username}\n` +
    `目标：当前用户的 $CODEX_HOME 或 ~/.codex/config.toml\n` +
    `备份：若原文件存在，先创建 0600 唯一时间戳备份；备份失败则不替换。\n` +
    `API 地址：${localBaseUrl.value.trim()}\n\n` +
    `任务入队不等于部署成功，提交后请打开执行日志确认。`,
  )
  if (!confirmed) return

  submitting.value = true
  submitError.value = ''
  result.value = null
  try {
    const data = await api.post('/integrations/sub2api/deploy-codex', {
      node_id: node.node_id,
      key_id: props.apiKey?.id,
      base_url: localBaseUrl.value.trim(),
    })
    result.value = data
    toast('部署任务已提交，请查看执行日志确认结果', 'success')
  } catch (error) {
    submitError.value = error.message
    toast(error.message, 'error')
  } finally {
    submitting.value = false
  }
}

watch(() => props.modelValue, (open) => { if (open) openSession() })
</script>

<template>
  <Modal :model-value="modelValue" title="部署 Codex 配置到节点" wide
         @update:model-value="emit('update:modelValue', $event)">
    <p class="text-2">
      使用密钥 <strong>{{ apiKey?.name || '未选择' }}</strong>（密钥保持遮罩）。
      先检查节点用户能否找到 codex 和 python3，缺少时不修改配置。脚本只备份并替换配置，不会安装或启动 Codex。
    </p>
    <p class="field-hint">自动部署需要 Worker 0.5.0 或更新版本；旧节点可下载配置后手动安装。</p>

    <div v-if="loadError" class="field">
      <p class="text-danger">{{ loadError }}</p>
      <button class="btn btn-sm" @click="load">重试</button>
    </div>

    <div class="field">
      <label class="field-label">目标节点 <span class="field-hint">必须手动选择，默认不选</span></label>
      <select v-model="nodeId" class="select" :disabled="loading || !!result">
        <option value="">请选择节点（不会自动选择）</option>
        <option v-for="node in nodes" :key="node.node_id" :value="node.node_id"
                :disabled="node.status !== 'online'">
          {{ node.name }} · {{ node.ip }}:{{ node.port }}
          <template v-if="node.status !== 'online'">（离线）</template>
          <template v-else-if="!credentialFor(node)">（未保存节点凭据）</template>
          <template v-else>（凭据用户：{{ credentialFor(node).username }}）</template>
        </option>
      </select>
      <p v-if="loading" class="text-3 small">正在获取节点和凭据…</p>
    </div>

    <div v-if="selectedNode" class="field">
      <label class="field-label">节点与凭据</label>
      <div class="table-wrap">
        <table class="table">
          <tbody>
            <tr>
              <td style="width:140px" class="text-3">节点</td>
              <td class="mono">{{ selectedNode.name }} · {{ selectedNode.ip }}:{{ selectedNode.port }}</td>
            </tr>
            <tr>
              <td class="text-3">当前节点凭据用户</td>
              <td class="mono">
                <template v-if="selectedCredential">{{ selectedCredential.username }}</template>
                <span v-else class="text-danger">未保存凭据</span>
              </td>
            </tr>
            <tr>
              <td class="text-3">在线状态</td>
              <td>
                <span class="badge" :class="selectedOnline ? 'completed' : 'offline'">
                  <span class="dot" />{{ selectedOnline ? '在线' : '离线' }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="!selectedCredential" class="text-danger small">
        该节点没有你的节点凭据（Linux 用户名），无法部署。请先到「设置」保存该节点的凭据；后端不会猜测或使用其他用户。
      </p>
      <p v-else-if="selectedRoot" class="text-danger small">
        节点凭据用户是 root，后端与部署脚本都会拒绝写入。
      </p>
    </div>

    <div class="field">
      <label class="field-label">API Base URL</label>
      <input v-model="localBaseUrl" class="input mono" type="url" :disabled="!!result"
             placeholder="http://<sub2api-host>:<port>/v1">
      <p class="field-hint">
        地址来自管理员保存的服务设置，可手动改为 Codex 客户端可达的完整地址；空值会被
        后端拒绝。后端会同步写入三处 URL（含 <code>/models</code> 目录地址）。
      </p>
      <p v-if="!baseUrlValid" class="text-3 small text-danger">填写合法完整地址后才能提交部署。</p>
    </div>

    <div v-if="submitError" class="field">
      <p class="text-danger">{{ submitError }}</p>
    </div>

    <div v-if="result" class="field deploy-result">
      <div class="card-head">
        <Icon name="check" :size="14" />
        <span class="card-title">任务已提交（尚未确认部署成功）</span>
      </div>
      <div class="table-wrap">
        <table class="table">
          <tbody>
            <tr><td class="text-3" style="width:120px">任务 ID</td><td class="mono">{{ result.task_id }}</td></tr>
            <tr><td class="text-3">节点</td><td class="mono">{{ result.node_name }} · {{ result.node_address }}</td></tr>
            <tr><td class="text-3">节点用户</td><td class="mono">{{ result.worker_user }}</td></tr>
            <tr><td class="text-3">API 地址</td><td class="mono">{{ result.base_url }}</td></tr>
          </tbody>
        </table>
      </div>
      <p class="text-2 small">{{ result.message }}</p>
      <p class="text-3 small">
        入队仅表示 Worker 接受了任务。请打开执行日志查看备份与原子替换是否成功；日志不会包含密钥或配置。
      </p>
      <a class="btn btn-primary" :href="result.log_url" target="_blank" rel="noopener">
        <Icon name="external" :size="14" /> 查看执行日志
      </a>
    </div>

    <template #footer>
      <button class="btn" @click="emit('update:modelValue', false)">关闭</button>
      <button v-if="result" class="btn" @click="again">再次部署（重新选择节点）</button>
      <button v-else class="btn btn-primary" :disabled="!canSubmit" @click="submit">
        {{ submitting ? '提交中…' : '提交部署' }}
      </button>
    </template>
  </Modal>
</template>

<style scoped>
.deploy-result { margin-top: 16px; }
.deploy-result .card-head { margin-bottom: 8px; }
</style>
