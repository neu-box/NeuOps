<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { marked } from 'marked'
import Modal from '../../../shared/ui/Modal.vue'
import { getService, getCodexConfig, getCodexSetupScript } from '../api'
import { toast } from '../../../shared/store'
import { downloadText } from '../../../shared/format'

const props = defineProps({ modelValue: Boolean, apiKey: Object })
const emit = defineEmits(['update:modelValue'])
const MODEL = 'gpt-6.1-sol'

const baseUrl = ref('')
const baseUrlValid = computed(() => {
  try {
    const parsed = new URL(baseUrl.value.trim())
    return (parsed.protocol === 'http:' || parsed.protocol === 'https:') &&
      !!parsed.hostname && !parsed.username && !parsed.password
  } catch {
    return false
  }
})
const serviceLoading = ref(false)
const serviceError = ref('')
const tutorial = ref('')
const tutorialLoading = ref(false)
const tutorialError = ref('')
const preview = ref('')
const previewLoading = ref(false)
const previewError = ref('')
let tutorialRequest = 0
let previewTimer = null

async function loadTutorial() {
  const requestId = ++tutorialRequest
  tutorialLoading.value = true
  tutorialError.value = ''
  tutorial.value = ''
  try {
    const response = await fetch('/api/guides/llm-usage', { cache: 'no-store' })
    if (!response.ok) throw new Error('教程暂时无法加载，请重试')
    const text = await response.text()
    if (requestId === tutorialRequest) tutorial.value = text
  } catch (error) {
    if (requestId === tutorialRequest) tutorialError.value = error.message
  } finally {
    if (requestId === tutorialRequest) tutorialLoading.value = false
  }
}

const tutorialHtml = () => marked.parse(tutorial.value)

async function loadService() {
  serviceLoading.value = true
  serviceError.value = ''
  baseUrl.value = ''
  try {
    const data = await getService()
    baseUrl.value = data.service?.public_base_url || ''
    if (!baseUrl.value) serviceError.value = '管理员尚未配置 sub2api 服务地址'
    else await loadPreview()
  } catch (error) {
    serviceError.value = error.message
  } finally {
    serviceLoading.value = false
  }
}

async function loadPreview() {
  if (!props.modelValue) return
  if (!props.apiKey?.id) {
    preview.value = ''
    previewError.value = '未选择个人 API Key'
    return
  }
  if (!baseUrlValid.value) {
    preview.value = ''
    previewError.value = '请填写完整、合法的 API Base URL（http:// 或 https://）'
    return
  }
  previewLoading.value = true
  previewError.value = ''
  try {
    const data = await getCodexConfig({
      keyId: props.apiKey.id,
      baseUrl: baseUrl.value.trim(),
    })
    preview.value = data.config || ''
  } catch (error) {
    preview.value = ''
    previewError.value = error.message
  } finally {
    previewLoading.value = false
  }
}

function schedulePreview() {
  if (previewTimer) clearTimeout(previewTimer)
  previewTimer = setTimeout(loadPreview, 250)
}

async function fetchSecretConfig() {
  if (!baseUrlValid.value) {
    throw new Error('请填写完整、合法的 API Base URL（http:// 或 https://）')
  }
  const data = await getCodexConfig({
      keyId: props.apiKey.id,
      baseUrl: baseUrl.value.trim(),
      includeSecret: true,
    })
  if (!data.config || data.config.includes('sk-neuops-placeholder')) {
    throw new Error('服务端未返回所选密钥配置')
  }
  return data.config
}

async function download() {
  try {
    const config = await fetchSecretConfig()
    const url = URL.createObjectURL(
      new Blob([config], { type: 'text/plain;charset=utf-8' }))
    const link = document.createElement('a')
    link.href = url
    link.download = 'config.toml'
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
    toast('config.toml 已下载，包含当前所选密钥', 'success')
  } catch (error) {
    toast(error.message, 'error')
  }
}

async function copyConfig() {
  try {
    await navigator.clipboard.writeText(await fetchSecretConfig())
    toast('配置已复制（含当前所选密钥），界面保持遮罩', 'success')
  } catch (error) {
    toast(error.message || '复制失败，请下载配置', 'error')
  }
}

async function downloadSetupScript() {
  if (!props.apiKey?.id) {
    toast('请先选择一个 API Key', 'error')
    return
  }
  if (!baseUrlValid.value) {
    toast('请先填写完整、合法的 API Base URL', 'error')
    return
  }
  try {
    const response = await getCodexSetupScript({
      keyId: props.apiKey.id,
      baseUrl: baseUrl.value.trim(),
    })
    downloadText('codex-setup.sh', await response.text(), 'text/x-shellscript')
    toast('codex-setup.sh 已下载，包含当前所选密钥与管理员配置的地址', 'success')
  } catch (error) {
    toast(error.message, 'error')
  }
}

watch(() => props.modelValue, (open) => {
  if (!open) return
  baseUrl.value = ''
  preview.value = ''
  previewError.value = ''
  loadTutorial()
  loadService()
})
watch(baseUrl, () => { if (props.modelValue) schedulePreview() })
watch(() => props.apiKey?.id, () => { if (props.modelValue) loadPreview() })
onBeforeUnmount(() => { if (previewTimer) clearTimeout(previewTimer) })
</script>

<template>
  <Modal :model-value="modelValue" title="Codex 使用教程" wide @update:model-value="emit('update:modelValue', $event)">
    <p class="text-2">
      密钥：{{ apiKey?.name || '未选择' }}。界面与配置预览始终遮罩密钥；只有「复制配置」「下载 config.toml」和「下载 codex-setup.sh」会写入当前所选密钥。
    </p>
    <div class="field">
      <label class="field-label">API Key</label>
      <div class="row">
        <span class="mono grow">••••••••••••••••</span>
      </div>
    </div>
    <div class="field">
      <label class="field-label">API Base URL</label>
      <input v-model="baseUrl" class="input mono" type="url"
             placeholder="http://sub2api-host:port/v1">
      <p v-if="serviceLoading" class="text-3 small">正在读取管理员配置的服务地址…</p>
      <p v-else-if="serviceError" class="text-3 small text-danger">{{ serviceError }}</p>
      <p class="field-hint">
        默认地址由管理员在「模型服务管理」保存，打开弹窗时从后端读取；可手动改为 Codex
        客户端可达的完整地址（<code>http://</code> 或 <code>https://</code>）。空值会被后端拒绝；
        三处 URL 由同一个输入派生。
      </p>
      <p v-if="!baseUrlValid" class="text-3 small text-danger">等待服务地址或填写合法完整地址后才能预览、复制或下载。</p>
    </div>
    <div class="field">
      <label class="field-label">模型</label>
      <input class="input mono" :value="MODEL" readonly>
      <p class="field-hint">初始模型与 review 模型均为 <code>{{ MODEL }}</code>，支持 Responses API。</p>
    </div>
    <div class="field">
      <label class="field-label">~/.codex/config.toml（设置了 CODEX_HOME 时放在该目录）</label>
      <textarea class="textarea mono usage-config" :value="preview" readonly spellcheck="false"
                placeholder="配置预览加载中…" />
      <p v-if="previewLoading" class="text-3 small">正在生成配置预览…</p>
      <p v-else-if="previewError" class="text-3 small text-danger">{{ previewError }}</p>
      <p v-else class="field-hint">预览中的 <code>experimental_bearer_token</code> 已替换为占位符。</p>
    </div>
    <p v-if="tutorialLoading" class="text-3">正在加载教程…</p>
    <div v-else-if="tutorialError" class="text-3">
      {{ tutorialError }} <button class="btn btn-sm" @click="loadTutorial">重试</button>
    </div>
    <div v-else class="usage-markdown" v-html="tutorialHtml()" />
    <template #footer>
      <button class="btn" @click="emit('update:modelValue', false)">关闭</button>
      <button class="btn" :disabled="!baseUrlValid || !apiKey?.id" @click="copyConfig">复制配置</button>
      <button class="btn" :disabled="!baseUrlValid || !apiKey?.id" @click="download">下载 config.toml</button>
      <button class="btn btn-primary" :disabled="!baseUrlValid || !apiKey?.id" @click="downloadSetupScript">
        下载 codex-setup.sh
      </button>
    </template>
  </Modal>
</template>

<style scoped>
.usage-config { min-height: 230px; }
.usage-markdown { line-height: 1.8; overflow-wrap: anywhere; }
.usage-markdown :deep(pre) { white-space: pre-wrap; overflow-wrap: anywhere; padding: 12px; background: var(--surface-2); border-radius: var(--radius); font-size: 12px; }
.usage-markdown :deep(ol), .usage-markdown :deep(ul) { padding-left: 22px; }
</style>
