<script setup>
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import Drawer from '../../../shared/ui/Drawer.vue'
import Icon from '../../../shared/ui/Icon.vue'
import { toast } from '../../../shared/store'
import { createDiscussion } from '../api'

defineProps({ modelValue: Boolean })
const emit = defineEmits(['update:modelValue'])
const router = useRouter()
const draft = reactive({
  title: '', body: '', kind: 'none', options: ['', ''], deadline: '',
  addAnswer: false, prompt: '', required: false,
})
const kinds = { none: '纯讨论', single: '单选', multiple: '多选', text: '仅填空' }
const hasChoices = computed(() => ['single', 'multiple'].includes(draft.kind))
const withAnswer = computed(() => draft.kind === 'text' || (hasChoices.value && draft.addAnswer))
const busy = ref(false)
const error = ref('')

async function publish() {
  if (busy.value) return
  error.value = ''
  const deadline = draft.deadline ? new Date(draft.deadline).getTime() / 1000 : null
  if (deadline !== null && !(deadline > Date.now() / 1000)) {
    error.value = '截止时间必须晚于当前时间'
    return
  }
  busy.value = true
  try {
    const { id } = await createDiscussion({
      title: draft.title.trim(), body: draft.body.trim(), deadline,
      poll_type: draft.kind, options: hasChoices.value ? draft.options : [],
      prompt: withAnswer.value ? (draft.prompt.trim() || (draft.kind === 'text' ? draft.title.trim() : '补充意见')) : '',
      answer_required: withAnswer.value && (draft.kind === 'text' || draft.required),
    })
    emit('update:modelValue', false)
    toast('讨论已发布', 'success')
    await router.push({ name: 'discussion-detail', params: { id } })
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <Drawer :model-value="modelValue" title="发起讨论" :busy="busy"
          @update:model-value="emit('update:modelValue', $event)">
    <form id="new-discussion" @submit.prevent="publish">
      <fieldset :disabled="busy">
        <label class="field">
          <span class="field-label">讨论标题</span>
          <input v-model="draft.title" class="input" placeholder="想和大家讨论什么？" required maxlength="120">
        </label>
        <label class="field">
          <span class="field-label">正文（选填）</span>
          <textarea v-model="draft.body" class="textarea" rows="5" maxlength="10000" placeholder="补充背景或方案" />
        </label>
        <div class="field">
          <span class="field-label">参与方式</span>
          <div class="tabs" role="group" aria-label="参与方式">
            <button v-for="(label, kind) in kinds" :key="kind" type="button" class="tab"
                    :class="{ active: draft.kind === kind }" :aria-pressed="draft.kind === kind"
                    @click="draft.kind = kind; error = ''">{{ label }}</button>
          </div>
        </div>
        <template v-if="hasChoices">
          <div class="field">
            <span class="field-label">投票选项</span>
            <div v-for="(_, i) in draft.options" :key="i" class="row">
              <span class="number">{{ i + 1 }}</span>
              <input v-model="draft.options[i]" class="input grow" required maxlength="160"
                     :aria-label="'选项 ' + (i + 1)" :placeholder="'选项 ' + (i + 1)">
              <button type="button" class="btn btn-icon btn-ghost" :disabled="draft.options.length <= 2"
                      :aria-label="'移除选项 ' + (i + 1)" title="移除选项" @click="draft.options.splice(i, 1)">
                <Icon name="close" />
              </button>
            </div>
            <button type="button" class="btn btn-sm add" :disabled="draft.options.length >= 20"
                    @click="draft.options.push('')"><Icon name="plus" :size="14" />添加选项</button>
          </div>
          <label class="row extra"><input v-model="draft.addAnswer" type="checkbox">附加填空</label>
        </template>
        <div v-if="withAnswer" class="field">
          <div class="row">
            <label class="field-label grow" for="prompt">填空问题</label>
            <label v-if="hasChoices" class="row"><input v-model="draft.required" type="checkbox">必填</label>
            <span v-else class="field-hint">必填</span>
          </div>
          <input id="prompt" v-model="draft.prompt" class="input" maxlength="160"
                 :placeholder="draft.kind === 'text' ? '默认使用讨论标题' : '补充意见'">
          <span class="field-hint">回答仅本人、发起人和管理员可见</span>
        </div>
        <label class="field deadline">
          <span class="field-label">自动截止时间（选填）</span>
          <input v-model="draft.deadline" type="datetime-local" class="input" max="9999-12-31T23:59">
        </label>
      </fieldset>
    </form>
    <template #footer>
      <div class="row wrap">
        <span class="text-danger grow" role="alert">{{ error }}</span>
        <button class="btn" :disabled="busy" @click="emit('update:modelValue', false)">取消</button>
        <button class="btn btn-primary" form="new-discussion" :disabled="busy">
          {{ busy ? '发布中…' : '发布讨论' }}
        </button>
      </div>
    </template>
  </Drawer>
</template>

<style scoped>
fieldset { min-width: 0; border: 0; padding: 0; margin: 0; }
.tabs { align-self: flex-start; flex-wrap: wrap; }
.tab { padding: 6px 12px; }
.add { align-self: flex-start; margin: 4px 0 0 30px; }
.number { width: 22px; font: 13px var(--mono); color: var(--text-2); text-align: center; }
.extra { margin: 0 0 14px; }
.deadline { padding-top: 16px; border-top: 1px solid var(--border); }
input[type="checkbox"] { accent-color: var(--accent); margin: 0; }
input[type="datetime-local"] { max-width: 280px; }
.text-danger { font-size: 13px; overflow-wrap: anywhere; }
</style>
