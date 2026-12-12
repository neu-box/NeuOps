<script setup>
defineProps({ modelValue: { type: [String, Number], default: '' } })
const emit = defineEmits(['update:modelValue'])
</script>

<template>
  <details class="timeout-option">
    <summary>
      危险参数：执行超时（可选）
      <span v-if="String(modelValue).trim()" class="timeout-current">已设置 {{ modelValue }} 秒</span>
    </summary>
    <div class="timeout-content">
      <label class="field">
        <span class="field-label">执行时限（秒）</span>
        <input :value="modelValue" type="number" min="0" step="any" class="input"
               placeholder="留空不设置任务级超时"
               @input="emit('update:modelValue', $event.target.value)">
      </label>
      <p class="timeout-warning">到期后系统将强制结束任务并清理本任务沙盒、容器，未保存的数据可能丢失，请留足时间。</p>
      <p class="field-hint text-danger">设置 timeout 的任务有机会优先调度，可参与限时任务窗口调度；实际顺序仍取决于优先级和可用资源。</p>
      <p class="field-hint">从任务实际开始执行时计时，排队不计入；留空仍可能受节点管理员设置的时限约束。</p>
    </div>
  </details>
</template>

<style scoped>
.timeout-option { margin: 0 0 14px; border: 1px solid var(--border); border-radius: var(--radius-sm); }
.timeout-option summary { padding: 10px 12px; cursor: pointer; color: var(--warning); font-size: 12px; overflow-wrap: anywhere; }
.timeout-current { margin-left: 6px; color: var(--text-2); }
.timeout-content { padding: 0 12px 10px; }
.timeout-content .field { max-width: 320px; margin-bottom: 8px; }
.timeout-content p { margin: 6px 0 0; line-height: 1.6; }
.timeout-warning { color: var(--warning); font-size: 12px; }
</style>
