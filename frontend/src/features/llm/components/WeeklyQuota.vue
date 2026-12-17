<script setup>
import { computed, ref, watch } from 'vue'
import { getWeeklyQuota } from '../api'
import { shareText, usageTime } from '../usage'

const props = defineProps({ groups: Array, revision: Number, admin: Boolean })
const emit = defineEmits(['denied'])
const windows = ref([])
const error = ref(false)
const now = ref(Date.now())
const groupNames = computed(() => new Map(props.groups.map(g => [g.id, g.name])))
const quotas = computed(() => windows.value.map(item => ({
  groups: item.group_ids.map(id => groupNames.value.get(id) || '#' + id).join(' / '),
  remaining: Date.parse(item.reset_at) > now.value ? item.remaining_percent : null,
  reset: item.reset_at,
  updated: item.updated_at,
})))

watch(() => props.revision, async (_, __, onCleanup) => {
  const controller = new AbortController()
  let timer
  onCleanup(() => {
    controller.abort()
    clearTimeout(timer)
  })
  try {
    const result = await getWeeklyQuota(props.admin, controller.signal)
    if (controller.signal.aborted) return
    error.value = false
    windows.value = result.windows
    // Retire an expired snapshot even if the page stays open across a reset.
    function updateClock() {
      now.value = Date.now()
      const resets = windows.value.map(w => Date.parse(w.reset_at)).filter(t => t > now.value)
      if (resets.length) timer = setTimeout(updateClock, Math.min(7 * 86400000, Math.min(...resets) - now.value))
    }
    updateClock()
  } catch (e) {
    if (controller.signal.aborted) return
    windows.value = []
    error.value = true
    if (e.status === 403) emit('denied')
  }
}, { immediate: true })
</script>

<template>
  <section v-if="error || quotas.length" class="quota" aria-label="Codex 共享周额度">
    <div v-if="error" class="text-2 small">Codex 周额度暂不可用</div>
    <div v-for="(q, index) in quotas" :key="index" class="window">
      <div class="label">
        <strong>Codex 周额度</strong>
        <span class="group">{{ q.groups }}</span>
      </div>
      <div v-if="q.remaining != null" class="meter" :class="{ low: q.remaining <= 30, critical: q.remaining <= 10 }">
        <strong>剩余 {{ shareText(q.remaining) }}</strong>
        <div class="track" aria-hidden="true"><div :style="{ width: q.remaining + '%' }"></div></div>
      </div>
      <span v-else class="text-2">待更新</span>
      <div class="times">
        <span v-if="q.remaining != null">重置 {{ usageTime(q.reset).slice(5, 16) }}</span>
        <span v-if="q.updated">更新于 {{ usageTime(q.updated).slice(5, 16) }}</span>
        <span v-if="q.updated || q.remaining != null">北京时间</span>
      </div>
    </div>
  </section>
</template>

<style scoped>
.quota { container-type: inline-size; margin-bottom: 14px; padding: 0 16px; border-block: 1px solid var(--border); }
.quota > .small { padding-block: 12px; }
.window { display: grid; grid-template-columns: minmax(160px, 1fr) minmax(200px, 1.4fr) auto; gap: 12px 24px; align-items: center; padding: 14px 0; }
.window + .window { border-top: 1px solid var(--border); }
.label, .meter, .times { display: flex; align-items: center; gap: 10px; }
.label, .times { flex-wrap: wrap; row-gap: 3px; }
.group { color: var(--text-2); font-size: 13px; overflow-wrap: anywhere; }
.meter { color: var(--success); font-variant-numeric: tabular-nums; }
.meter.low { color: var(--warning); }
.meter.critical { color: var(--danger); }
.track { flex: 1; height: 7px; border-radius: 4px; background: var(--border); overflow: hidden; }
.track div { height: 100%; background: currentColor; }
.times { color: var(--text-2); font-size: 12px; font-variant-numeric: tabular-nums; }
@container (max-width: 800px) {
  .window { grid-template-columns: 1fr 1fr; gap: 8px 16px; }
  .times { grid-column: 1 / -1; }
}
@container (max-width: 490px) {
  .window { grid-template-columns: minmax(0, 1fr); }
}
</style>
