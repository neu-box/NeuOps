<script setup>
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'

const props = defineProps({
  modelValue: Boolean,
  title: { type: String, default: '' },
  busy: Boolean,
  wide: Boolean,
  centered: Boolean,
})
const emit = defineEmits(['update:modelValue'])
const panel = ref(null)
let previousFocus = null
let previousOverflow = ''
let locked = false

function close() {
  if (!props.busy) emit('update:modelValue', false)
}

function onKeydown(event) {
  if (!props.modelValue) return
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    close()
  } else if (event.key === 'Tab' && panel.value) {
    const items = [...panel.value.querySelectorAll(
      'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]',
    )].filter(element => element.getClientRects().length > 0)
    const first = items[0]
    const last = items.at(-1)
    if (!first) {
      event.preventDefault()
      panel.value.focus()
    } else if (event.shiftKey && (document.activeElement === first || document.activeElement === panel.value)) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && (document.activeElement === last || document.activeElement === panel.value)) {
      event.preventDefault()
      first.focus()
    }
  }
}

function unlock() {
  if (!locked) return
  document.removeEventListener('keydown', onKeydown, true)
  document.body.style.overflow = previousOverflow
  locked = false
  if (previousFocus?.isConnected) previousFocus.focus()
}

watch(() => props.modelValue, async open => {
  if (typeof document === 'undefined' || !document.body) return
  if (!open) { unlock(); return }
  previousFocus = document.activeElement
  previousOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  document.addEventListener('keydown', onKeydown, true)
  locked = true
  await nextTick()
  if (props.modelValue) panel.value?.focus?.()
}, { immediate: true })
onBeforeUnmount(unlock)
</script>

<template>
  <Teleport to="body">
    <div v-if="modelValue" class="drawer-overlay" :class="{ centered }">
      <section ref="panel" class="drawer-panel" :class="{ wide }" role="dialog" aria-modal="true"
               :aria-label="title" tabindex="-1">
        <header class="drawer-head">
          <div>
            <h2 class="drawer-title">{{ title }}</h2>
            <slot name="description" />
          </div>
          <button class="btn btn-ghost btn-icon" :disabled="busy" aria-label="关闭面板" @click="close">×</button>
        </header>
        <div class="drawer-body"><slot /></div>
        <footer v-if="$slots.footer" class="drawer-foot"><slot name="footer" /></footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.drawer-overlay { position: fixed; inset: 0; z-index: 200; display: flex; justify-content: flex-end; background: rgba(0, 0, 0, .32); }
.drawer-panel { display: flex; flex-direction: column; width: min(680px, 100%); height: 100vh; height: 100dvh; min-width: 0; background: var(--surface); border-left: 1px solid var(--border); box-shadow: var(--shadow-lg); outline: none; animation: drawer-in .16s ease-out; }
.centered { align-items:center; justify-content:center; padding:16px; }
.centered .drawer-panel { width:min(760px,100%); height:auto; max-height:94dvh; border:1px solid var(--border); border-radius:var(--radius); overflow:hidden; animation:none; }
.drawer-panel.wide { width: min(1080px, 100%); }
.drawer-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding: 18px 22px; border-bottom: 1px solid var(--border); }
.drawer-head > div { min-width: 0; }
.drawer-title { margin: 0; font-size: 17px; }
.drawer-head > button { flex-shrink: 0; font-size: 21px; line-height: 1; }
.drawer-body { flex: 1; min-height: 0; padding: 20px 22px; overflow-y: auto; overscroll-behavior: contain; }
.drawer-foot { padding: 14px 22px; border-top: 1px solid var(--border); background: var(--surface); }
@keyframes drawer-in { from { transform: translateX(24px); opacity: .5; } to { transform: translateX(0); opacity: 1; } }
@media (max-width: 700px) { .drawer-head, .drawer-body, .drawer-foot { padding-left: 16px; padding-right: 16px; } }
@media (prefers-reduced-motion: reduce) { .drawer-panel { animation: none; } }
</style>
