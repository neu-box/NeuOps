<script setup>
import { computed, ref, watch } from 'vue'
import Icon from '../../../shared/ui/Icon.vue'
import { getUsage } from '../api'
import { usageTime, usageCost, usageNumber } from '../usage'

const props = defineProps({ revision: Number, keyNames: Map, adminUserId: Number })
const title = computed(() => props.adminUserId ? '用户调用记录' : '个人调用记录')
const emit = defineEmits(['denied'])
const days = ref(7)
const page = ref(1)
const data = ref(null)
const loading = ref(false)
const retry = ref(0)
const pages = computed(() => data.value ? Math.ceil(data.value.total / data.value.page_size) : 0)

const filters = [days, () => props.revision, () => props.adminUserId]
watch(filters, () => { page.value = 1 })
watch([...filters, page, retry], async (_, __, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  loading.value = true
  try {
    const result = await getUsage(days.value, page.value, controller.signal, props.adminUserId)
    if (controller.signal.aborted) return
    data.value = result
    if (page.value > Math.max(1, pages.value)) page.value = Math.max(1, pages.value)
  } catch (e) {
    if (controller.signal.aborted) return
    data.value = null
    if (e.status === 403) emit('denied')
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })

function duration(ms) {
  if (ms == null) return '—'
  return ms < 1000 ? ms + ' ms' : (ms / 1000).toFixed(2) + ' s'
}
</script>

<template>
  <section class="card history" :aria-label="title" :aria-busy="loading">
    <div class="card-head">
      <Icon name="clock" :size="14" />
      <span class="card-title">{{ title }}</span>
      <span v-if="data && !loading" class="card-sub">共 {{ usageNumber(data.total) }} 条</span>
      <span class="spacer" />
      <select class="select input-sm" aria-label="记录时间范围" v-model.number="days">
        <option :value="1">今日</option>
        <option :value="7">近 7 天</option>
        <option :value="30">近 30 天</option>
      </select>
    </div>
    <div v-if="loading" class="empty-state">正在读取调用记录…</div>
    <div v-else-if="!data" class="empty-state">
      调用记录暂不可用
      <button class="btn btn-sm" @click="retry++">重试</button>
    </div>
    <div v-else-if="!data.items.length" class="empty-state">该时段暂无调用记录</div>
    <template v-else>
      <div class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>时间（北京）</th><th>模型 / 密钥名称</th>
              <th>输入 Token</th><th>输出 Token</th><th>缓存读取 / 写入</th>
              <th>耗时</th><th>实际扣费</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in data.items" :key="item.id">
              <td data-label="北京时间">{{ usageTime(item.created_at) }}</td>
              <td data-label="模型 / 密钥">
                <div class="cell-main">{{ item.model || '—' }}</div>
                <div class="cell-sub">{{ keyNames?.get(item.api_key_id) || item.key_name || (item.api_key_id ? '#' + item.api_key_id : '—') }}</div>
              </td>
              <td data-label="输入 Token">{{ usageNumber(item.input_tokens) }}</td>
              <td data-label="输出 Token">{{ usageNumber(item.output_tokens) }}</td>
              <td data-label="缓存读取 / 写入">{{ usageNumber(item.cache_read_tokens) }} / {{ usageNumber(item.cache_creation_tokens) }}</td>
              <td data-label="耗时">{{ duration(item.duration_ms) }}</td>
              <td data-label="实际扣费">{{ usageCost(item.actual_cost) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="pages > 1" class="pager">
        <button class="btn btn-icon" title="上一页" aria-label="上一页" :disabled="page <= 1" @click="page--">
          <Icon name="chevron-right" style="transform: rotate(180deg)" />
        </button>
        <span>{{ page }} / {{ pages }}</span>
        <button class="btn btn-icon" title="下一页" aria-label="下一页" :disabled="page >= pages" @click="page++">
          <Icon name="chevron-right" />
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.history { container-type: inline-size; }
.card-head { flex-wrap: wrap; }
.select { width: auto; }
.table { font-variant-numeric: tabular-nums; }
.table th { letter-spacing: 0; color: var(--text-2); }
.table td:nth-child(2) { overflow-wrap: anywhere; min-width: 112px; }
.table td:not(:nth-child(2)) { white-space: nowrap; }
.table :is(th,td):nth-child(n+3) { text-align: right; }
.pager { display: flex; justify-content: flex-end; align-items: center; gap: 12px; padding: 10px 16px; font-size: 13px; border-top: 1px solid var(--border); }
@container (max-width: 800px) {
  .table thead { display: none; }
  .table tr { display: block; border-bottom: 1px solid var(--border); padding: 10px 14px; }
  .table tr:last-child { border-bottom: 0; }
  .table td { display: grid; grid-template-columns: 100px minmax(0, 1fr); gap: 0 6px; text-align: right; padding: 3px 0; border: none; }
  .table td::before { content: attr(data-label); text-align: left; color: var(--text-2); }
  .cell-sub { grid-column: 2; }
}
</style>
