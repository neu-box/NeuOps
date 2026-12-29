<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { setPolling } from '../../../shared/composables/polling'
import { toast } from '../../../shared/store'
import { getRuntime, updateRuntime, resetRuntime } from '../api'
import { changes, draftFrom, groupCards, modes, policies } from '../settings'

const props = defineProps({ node: { type: Object, required: true } })
const emit = defineEmits(['updated', 'busy'])
const config = ref(null)
const draft = ref(null)
const error = ref('')
const saving = ref(false)
const groups = computed(() => groupCards(config.value.devices))
const pool = computed(() => config.value.protection)
const patch = computed(() => changes(config.value, draft.value))
const dirty = computed(() => !!draft.value && Object.keys(patch.value).length > 1)
const invalid = computed(() => {
  const d = draft.value
  if (d.mode === 'manual' && !d.cards.length) return '请至少选择一张保护卡，或切换到关闭模式'
  if (d.enabled && (!(d.minutes > 0) || d.minutes * 60 < Math.max(d.warning * 60, d.interval)))
    return '空闲时间必须大于 0，且不得短于提前预警时间或采样间隔'
  return ''
})
let request = 0
let stop
function accept(data) {
  config.value = data
  draft.value = draftFrom(data)
  error.value = ''
  emit('updated', data)
}
async function refresh() {
  if (saving.value || dirty.value) return
  const seq = ++request
  try {
    const data = await getRuntime(props.node.node_id)
    if (seq === request && !dirty.value) accept(data)
  } catch (e) {
    if (seq === request) error.value = e.message
  }
}
onMounted(() => {
  refresh()
  stop = setPolling(() => {
    if (pool.value?.pending.length || config.value?.pending_policy || pool.value?.error) return refresh()
  }, 5000)
})
onBeforeUnmount(() => { request++; stop?.() })
async function save(reset = false) {
  if (saving.value || (reset && !confirm('恢复该节点的启动配置？已在执行的任务会继续运行。'))) return
  const seq = ++request
  saving.value = true
  emit('busy', true)
  try {
    const id = props.node.node_id
    const data = await (reset ? resetRuntime(id, pool.value.revision) : updateRuntime(id, patch.value))
    if (request !== seq) return
    accept(data)
    toast(data.protection.pending.length || data.pending_policy ? '配置已保存，部分变更等待生效' : '配置已生效', 'success')
  } catch (e) {
    error.value = e.message
  } finally {
    saving.value = false
    emit('busy', false)
  }
}
function toggle(ids) {
  const cards = new Set(draft.value.mode === 'off' ? [] : draft.value.cards)
  const clear = ids.every(id => cards.has(id))
  ids.forEach(id => clear ? cards.delete(id) : cards.add(id))
  draft.value.mode = 'manual'
  draft.value.cards = [...cards].sort((a,b) => a-b)
}
function cardState(id) {
  if (pool.value.pending.includes(id)) return pool.value.target.includes(id) ? '等待加入' : '等待移除'
  if (pool.value.active.includes(id)) return '已保护'
  const busy = props.node.dev_status?.[id]
  return busy == null ? '状态未知' : busy ? '使用中' : '空闲'
}
</script>

<template>
  <p v-if="error" class="message text-danger">{{ error }}</p>
  <div v-if="!draft && !error" class="message">正在读取配置…</div>
  <form v-if="draft" @submit.prevent="save()">
    <fieldset class="config-grid" :disabled="saving">
      <section>
        <h3>调度策略</h3>
        <label v-for="([name, desc], key) in policies" :key="key" class="choice" :class="{ chosen: draft.policy === key }">
          <input type="radio" v-model="draft.policy" :value="key" name="policy">
          <span><b>{{ name }}</b><small>{{ desc }}</small></span>
        </label>
        <p v-if="config.pending_policy" class="notice">当前为 {{ policies[config.policy][0] }}，抢占处理完成后切换。</p>
        <div class="row idle-heading">
          <h3 class="grow">空闲任务回收</h3>
          <input class="switch" v-model="draft.enabled" aria-label="空闲任务回收" type="checkbox">
        </div>
        <template v-if="draft.enabled">
          <label class="row"><span class="grow">连续空闲时间</span><input class="input" required type="number" min="0" step="any" v-model.number="draft.minutes"> 分钟</label>
          <small>预热 {{ draft.warmup }} 分钟，全部分配卡利用率 ≤ {{ draft.threshold }}% 时开始计时。</small>
          <details>
            <summary>高级设置</summary>
            <label v-for="[key, title, unit] in [['warmup','启动预热','分钟'],['warning','提前预警','分钟'],['interval','采样间隔','秒'],['threshold','利用率阈值','%']]" :key="key" class="row">
              <span class="grow">{{ title }}</span>
              <input class="input" required type="number" :min="key === 'interval' ? 1 : 0" :max="key === 'threshold' ? 100 : undefined" step="any" v-model.number="draft[key]"> {{ unit }}
            </label>
          </details>
        </template>
        <small v-else>已关闭节点空闲回收。</small>
      </section>
      <section>
        <div class="row">
          <h3 class="grow">默认保护卡</h3>
          <div class="tabs"><button type="button" class="tab" v-for="(name, key) in modes" :key="key"
            :class="{ active: draft.mode === key }" @click="draft.mode = key">{{ name }}</button></div>
        </div>
        <small>保护卡仍可由 NeuBox 调度，限制普通宿主机进程直接使用。点击设备可切换到手动模式。</small>
        <small v-if="draft.mode === 'auto'">自动选择半数设备，向上取整。保存后显示实际选择。</small>
        <div v-for="[label, ids] in groups" :key="label" class="numa">
          <div class="row"><b>{{ label }}</b><button type="button" class="btn btn-ghost btn-sm" @click="toggle(ids)">
            {{ draft.mode !== 'off' && ids.every(id => draft.cards.includes(id)) ? '清空' : '全选' }}</button></div>
          <div class="devices">
            <button v-for="id in ids" :key="id" type="button" class="device"
              :class="{ pending: pool.pending.includes(id), chosen: draft.mode !== 'off' && draft.cards.includes(id) }"
              :aria-pressed="draft.mode !== 'off' && draft.cards.includes(id)" @click="toggle([id])">
              <b>设备 {{ id }}</b><span>{{ cardState(id) }}</span>
            </button>
          </div>
        </div>
        <p v-if="!groups.length" class="message">该节点没有受管设备</p>
        <p class="notice" v-if="pool.pending.length">设备 {{ pool.pending.join('、') }} 等待空闲确认，期间暂停新分配。</p>
        <p v-if="pool.error" class="text-danger">{{ pool.error }}</p>
        <small>已保护 {{ pool.active.length }} 张　·　待生效 {{ pool.pending.length }} 张</small>
      </section>
    </fieldset>
    <div class="row foot">
      <button type="button" class="btn btn-ghost" :disabled="saving" @click="save(true)">恢复启动配置</button>
      <span class="grow text-danger small">{{ invalid }}</span>
      <button type="button" class="btn" :disabled="saving" @click="draft = draftFrom(config); error = ''">取消</button>
      <button class="btn btn-primary" :disabled="saving || !dirty || !!invalid">{{ saving ? '保存中…' : '保存配置' }}</button>
    </div>
  </form>
</template>

<style scoped>
.config-grid{min-width:0;border:none;padding:0;margin:0;display:grid;grid-template-columns:36% minmax(0,1fr)}
section,.message,.foot{padding:20px 24px}
section:first-child{border-right:1px solid var(--border)}
h3{font-size:15px;margin:0}
small{display:block;margin-top:6px;color:var(--text-2);font-size:12px;line-height:1.6}
.choice,.device{display:flex;gap:12px;border:1px solid var(--border-strong);border-radius:8px;padding:13px;margin-top:10px;align-items:center;cursor:pointer;background:var(--surface);color:var(--text)}
input{accent-color:var(--accent)}
.chosen{color:var(--accent);border-color:var(--accent);background:var(--accent-soft)}
.idle-heading{margin:21px 0 13px;border-top:1px solid var(--border);padding-top:19px}
.input{width:90px}
.switch{appearance:none;background:var(--border-strong);width:34px;border-radius:20px;padding:3px;cursor:pointer}
.switch:checked{background:var(--accent)}
.switch:before{content:'';display:block;background:white;border-radius:50%;width:14px;height:14px}
.switch:checked:before{transform:translateX(14px)}
summary{margin:10px 0;cursor:pointer;color:var(--accent);font-size:13px}
details .row{margin-top:6px}
.numa{margin:20px 0}
.numa .row{color:var(--text-2);font:13px var(--mono)}
.numa .row::after{content:'';height:1px;flex:1;background:var(--border)}
.devices{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}
.device{flex-direction:column;align-items:stretch;text-align:left;gap:13px;position:relative;font-size:12px}
.device b{font-size:14px}
.device::after{content:'';position:absolute;top:13px;right:10px;width:15px;height:15px;text-align:center;line-height:14px;border:1px solid currentColor;border-radius:4px}
.device.chosen::after{content:'✓'}
.device.pending,.notice{background:var(--warning-soft);color:var(--warning);border:1px dashed currentColor}
.notice{padding:11px;border-radius:6px;font-size:13px}
.foot{border-top:1px solid var(--border);flex-wrap:wrap}
@media(max-width:1120px){.config-grid{grid-template-columns:1fr}section:first-child{border:0;border-bottom:1px solid var(--border)}}
@media(max-width:650px){.devices{grid-template-columns:repeat(2,1fr)}section,.foot{padding:14px}.row{flex-wrap:wrap}}
</style>
