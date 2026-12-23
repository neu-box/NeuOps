import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { parseTime } from '../../shared/format.js'

function readSource(source) {
  return typeof source === 'function' ? source() : source?.value
}

function numberValue(...values) {
  for (const value of values) {
    if (value == null || value === '') continue
    const number = Number(value)
    if (Number.isFinite(number) && number >= 0) return number
  }
  return null
}

function timestampValue(value) {
  return parseTime(value)?.getTime() ?? null
}

function differenceSeconds(start, end) {
  if (start == null || end == null) return null
  return Math.max(0, (end - start) / 1000)
}

/** Derive display-only queue and runtime values from the Worker task record. */
export function useTaskTiming(source) {
  const now = ref(Date.now())
  let timer = null

  const task = () => readSource(source) || {}
  const startedAt = computed(() => task().execution_started_at
    ?? task().started_at
    ?? task().result?.execution_started_at
    ?? task().result?.started_at
    ?? null)
  const finishedAt = computed(() => task().finished_at ?? task().result?.finished_at ?? null)
  const createdMs = computed(() => timestampValue(task().created_at))
  const startedMs = computed(() => timestampValue(startedAt.value))
  const finishedMs = computed(() => timestampValue(finishedAt.value))
  const queueDuration = computed(() => differenceSeconds(createdMs.value, startedMs.value))
  const runtimeDuration = computed(() => {
    const record = task()
    const saved = numberValue(
      record.duration_seconds,
      record.result?.duration_seconds,
      record.result?.elapsed_seconds,
    )
    if (saved != null && record.status !== 'running') return saved
    if (startedMs.value != null && finishedMs.value != null) {
      return differenceSeconds(startedMs.value, finishedMs.value)
    }
    if (record.status === 'running' && startedMs.value != null) {
      return Math.max(0, (now.value - startedMs.value) / 1000)
    }
    return saved
  })

  function stopTimer() {
    if (timer != null) clearInterval(timer)
    timer = null
  }

  function syncTimer() {
    stopTimer()
    if (task().status !== 'running' || startedMs.value == null) return
    timer = setInterval(() => { now.value = Date.now() }, 1000)
  }

  watch(() => {
    const record = task()
    return [record.status, record.execution_started_at, record.started_at,
      record.result?.execution_started_at, record.result?.started_at]
  }, syncTimer, { immediate: true })
  onBeforeUnmount(stopTimer)

  return { startedAt, finishedAt, queueDuration, runtimeDuration }
}
