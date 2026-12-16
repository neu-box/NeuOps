<script setup>
import { computed, ref, watch } from 'vue'
import { getUsageSummary } from '../api'
import { shareText, usageCost, usageNumber, usageShare } from '../usage'

const props = defineProps({ revision: Number, adminUserId: Number })
const emit = defineEmits(['denied'])
const periods = ref([])
const loading = ref(false)
const retry = ref(0)
const metrics = [
  { field: 'total_actual_cost', name: '实际扣费', format: usageCost },
  { field: 'total_tokens', name: 'Token', format: usageNumber },
  { field: 'total_requests', name: '请求次数', format: usageNumber },
]

const summaries = computed(() => periods.value.map(period => ({
  ...period,
  rows: metrics.map(({ field, name, format }) => {
    const mine = period.personal?.[field]
    const pool = period.pool?.[field]
    return { name, mine: format(mine), pool: format(pool), share: usageShare(mine, pool) }
  }),
})))

watch([() => props.revision, () => props.adminUserId, retry], async (_, __, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  loading.value = true
  try {
    const data = await getUsageSummary(controller.signal, props.adminUserId)
    if (!controller.signal.aborted) periods.value = data.periods
  } catch (e) {
    if (controller.signal.aborted) return
    periods.value = []
    if (e.status === 403) emit('denied')
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <section :aria-label="adminUserId ? '用户用量' : '我的用量'" :aria-busy="loading" class="usage-summary">
    <div v-if="loading && !summaries.length" class="message">正在读取个人用量…</div>
    <div v-else-if="!summaries.length" class="message">
      用量统计暂不可用
      <button class="btn btn-sm" @click="retry++">重试</button>
    </div>
    <div v-else class="periods">
      <article v-for="period in summaries" :key="period.days" class="stat period">
        <h2>
          {{ period.days === 1 ? '今日用量' : '近 7 天用量' }}
          <span>{{ period.start_date.slice(5) }}{{ period.days > 1 ? ' 至 ' + period.end_date.slice(5) : '' }} · 北京时间</span>
        </h2>
        <div v-if="!period.personal" class="message">
          个人用量暂不可用
          <button class="btn btn-sm" :disabled="loading" @click="retry++">重试</button>
        </div>
        <template v-else>
          <table>
            <thead>
              <tr>
                <th></th><th>{{ adminUserId ? '该用户' : '我' }}</th>
                <th>全池总量</th><th>{{ adminUserId ? '用户占比' : '我的占比' }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in period.rows" :key="row.name">
                <th scope="row">{{ row.name }}</th>
                <td>{{ row.mine }}</td>
                <td>{{ row.pool }}</td>
                <td>
                  {{ shareText(row.share) }}
                  <div v-if="row.share != null" class="track" aria-hidden="true">
                    <div :style="{ width: row.share + '%' }"></div>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-if="!period.pool" class="message">全池统计暂不可用</div>
        </template>
      </article>
    </div>
  </section>
</template>

<style scoped>
.usage-summary { container-type: inline-size; margin-bottom: 18px; }
.usage-summary[aria-busy="true"] > .message { min-height: 220px; }
.periods { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
.period { min-width: 0; border-radius: 8px; }
h2 { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 12px; font-size: 15px; margin-bottom: 8px; }
h2 span, thead th, .message { color: var(--text-2); font-size: 12px; font-weight: 400; }
h2 span { margin-left: auto; }
.message { display: flex; justify-content: center; align-items: center; gap: 12px; padding: 12px 0; }
table { width: 100%; border-collapse: collapse; text-align: right; font-size: 13px; font-variant-numeric: tabular-nums; }
td, th { padding: 7px 0 7px 8px; }
th:first-child { text-align: left; padding-left: 0; font-weight: 500; white-space: nowrap; }
tbody tr { border-top: 1px solid var(--border); }
td { overflow-wrap: anywhere; }
td:nth-child(2) { font-weight: 600; }
td:nth-child(3) { color: var(--text-2); }
td:last-child { width: 22%; color: var(--accent); font-weight: 600; white-space: nowrap; }
.track { margin: 3px 0 0 auto; max-width: 94px; height: 4px; background: var(--border); border-radius: 2px; overflow: hidden; }
.track div { background: currentColor; height: 100%; }
@container (max-width: 820px) {
  .periods { grid-template-columns: minmax(0, 1fr); }
  .usage-summary[aria-busy="true"] > .message { min-height: 425px; }
}
@container (max-width: 410px) {
  .period { padding: 10px; }
  table { font-size: 12px; }
  td, th { padding-left: 4px; }
}
</style>
