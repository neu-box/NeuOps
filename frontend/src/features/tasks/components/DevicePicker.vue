<script setup>
import { computed } from 'vue'
import { nodeDevices, canSelectDevice, telemetryNote } from '../../nodes/devices'
import { groupCards } from '../../nodes/settings'
import { deviceTelemetryState } from '../../../shared/format'

const props = defineProps({
  node: { type: Object, required: true },
  deviceIds: { type: Array, required: true },
})
const emit = defineEmits(['update:deviceIds'])

const cards = computed(() => nodeDevices(props.node))
const groups = computed(() => {
  const byNuma = groupCards(cards.value.map(c => ({ id: c.minor, numa: c.numa_node })))
  return byNuma.map(([label, ids]) => [label, cards.value.filter(c => ids.includes(c.minor))])
})

function toggleDevice(card) {
  if (!canSelectDevice(props.node, card)) return
  const ids = new Set(props.deviceIds)
  if (ids.has(card.minor)) ids.delete(card.minor)
  else ids.add(card.minor)
  emit('update:deviceIds', [...ids].sort((a, b) => a - b))
}
</script>

<template>
  <div class="device-picker">
    <div v-for="[label, group] in groups" :key="label" class="device-group">
      <span class="small text-3">{{ label }}</span>
      <div class="options">
        <button v-for="card in group" :key="card.minor" type="button" class="btn btn-sm"
                :aria-pressed="deviceIds.includes(card.minor)"
                :disabled="!canSelectDevice(node, card)" @click="toggleDevice(card)">
          卡 {{ card.minor }}
          <span class="small">{{ canSelectDevice(node, card) ? deviceTelemetryState(card) : '不可指定' }}</span>
        </button>
      </div>
    </div>
    <span v-if="!cards.length" class="field-hint">当前节点暂无可指定的卡号</span>
    <span v-else class="field-hint">占用中的卡可排队等待，实际分配以节点调度为准。</span>
    <span v-if="telemetryNote(node)" class="small" style="color:var(--warning)">{{ telemetryNote(node) }}</span>
  </div>
</template>

<style scoped>
.device-picker { display: block; margin-top: 12px; }
.device-group { display: grid; grid-template-columns: 72px 1fr; align-items: center; margin-bottom: 8px; }
.options { display: flex; flex-wrap: wrap; gap: 6px; }
.options .small { color: var(--text-3); }
.options [aria-pressed="true"] { color: var(--accent); background: var(--accent-soft); border-color: var(--accent); }
.options [aria-pressed="true"] .small { color: inherit; }
</style>
