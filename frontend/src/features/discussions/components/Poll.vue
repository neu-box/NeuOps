<script setup>
import { computed, ref, watch } from 'vue'
import Drawer from '../../../shared/ui/Drawer.vue'
import Icon from '../../../shared/ui/Icon.vue'
import { formatTime } from '../../../shared/format'
import { listAnswers } from '../api'

const props = defineProps({
  item: { type: Object, required: true },
  busy: Boolean,
  manager: Boolean,
})
const emit = defineEmits(['vote'])
const selection = ref([])
const answer = ref('')
const answersOpen = ref(false)
const responses = ref([])
const page = ref(1)
const more = ref(false)
const loading = ref(false)
const error = ref('')
const kind = computed(() => props.item.poll_type)
const closed = computed(() => !!props.item.closed_at)
const types = { single: '单选投票', multiple: '多选投票', text: '填空' }

const dirty = ref(false)
function restore() {
  selection.value = props.item.my_vote?.option_ids.slice() || []
  answer.value = props.item.my_vote?.answer || ''
  dirty.value = false
}
watch(() => props.item, () => {
  if (!dirty.value || closed.value) restore()
}, { immediate: true })

function selectOne(id) {
  selection.value = [id]
  dirty.value = true
}
const changed = computed(() => {
  const vote = props.item.my_vote
  return !vote || answer.value.trim() !== vote.answer ||
    selection.value.length !== vote.option_ids.length ||
    selection.value.some(id => !vote.option_ids.includes(id))
})
const ready = computed(() => changed.value && !closed.value && !props.busy &&
  (kind.value === 'text' || selection.value.length > 0) &&
  (!props.item.answer_required || !!answer.value.trim()))

function submit() {
  if (!ready.value) return
  emit('vote', { option_ids: [...selection.value], answer: answer.value.trim() },
    () => { dirty.value = false })
}

function percentage(count) {
  return props.item.participant_count ? Math.round(1000 * count / props.item.participant_count) / 10 : 0
}

async function showAnswers(number = 1) {
  if (loading.value) return
  answersOpen.value = true
  error.value = ''
  loading.value = true
  try {
    const data = await listAnswers(props.item.id, number)
    responses.value = data.items
    page.value = number
    more.value = data.more
  } catch (e) {
    error.value = e.message
    responses.value = []
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <section class="poll">
    <div class="row wrap head">
      <h2>{{ types[kind] }}</h2>
      <span class="text-2">{{ item.participant_count }} 人参与</span>
      <span v-if="item.voted" class="badge accent"><Icon name="check" :size="12" />已参与</span>
      <span class="spacer" />
      <button v-if="manager && item.prompt" class="btn btn-sm" @click="showAnswers()">
        <Icon name="eye" :size="14" />查看填空回答
      </button>
    </div>
    <form @submit.prevent="submit">
      <fieldset v-if="item.options.length" :disabled="busy || closed" :aria-label="types[kind]">
        <label v-for="option in item.options" :key="option.id" class="option"
               :class="{ chosen: selection.includes(option.id), closed }">
          <input v-if="kind === 'single'" type="radio" name="vote" :value="option.id"
                 :checked="selection.includes(option.id)" @change="selectOne(option.id)">
          <input v-else v-model="selection" type="checkbox" :value="option.id" @change="dirty = true">
          <span class="choice">{{ option.label }}</span>
          <span class="count">{{ option.count }} 票 · {{ percentage(option.count) }}%</span>
          <span class="track" aria-hidden="true">
            <span :style="{ width: percentage(option.count) + '%' }" />
          </span>
        </label>
      </fieldset>
      <label v-if="item.prompt && !closed" class="field prompt">
        <span class="field-label">{{ item.prompt }}（{{ item.answer_required ? '必填' : '选填' }}）</span>
        <textarea v-model="answer" class="textarea" :disabled="busy" :required="item.answer_required"
                  maxlength="2000" rows="3" placeholder="填写你的回答" @input="dirty = true" />
        <span class="visibility">仅你、发起人和管理员可见</span>
      </label>
      <div v-else-if="item.prompt" class="prompt">
        <div class="field-label">{{ item.prompt }}</div>
        <p v-if="item.my_vote?.answer" class="answer">我的回答：{{ item.my_vote.answer }}</p>
      </div>
      <div v-if="!closed" class="row wrap actions">
        <button class="btn btn-primary" :disabled="!ready">
          {{ item.voted ? '保存修改' : kind === 'text' ? '提交回答' : '提交投票' }}
        </button>
        <button v-if="item.voted && changed" type="button" class="btn btn-ghost" :disabled="busy"
                @click="restore">取消修改</button>
        <span v-if="kind === 'multiple'" class="text-2">占比按参与人数计算</span>
      </div>
    </form>
    <Drawer v-if="manager" v-model="answersOpen" title="填空回答">
      <h2>{{ item.prompt }}</h2>
      <p v-if="loading" class="text-2">加载中…</p>
      <p v-else-if="error" role="alert" class="text-danger">{{ error }}</p>
      <p v-else-if="!responses.length" class="text-2">暂无回答</p>
      <article v-for="r in responses" v-else :key="r.author" class="response">
        <div class="row wrap"><b>{{ r.author }}</b><span class="text-2">{{ formatTime(r.updated_at) }}</span></div>
        <div class="answer">{{ r.answer }}</div>
      </article>
      <template #footer>
        <div class="row">
          <button class="btn btn-sm" :disabled="loading || page <= 1" @click="showAnswers(page - 1)">上一页</button>
          第 {{ page }} 页
          <button class="btn btn-sm" :disabled="loading || !more" @click="showAnswers(page + 1)">下一页</button>
          <span class="spacer" />
          <button class="btn btn-sm" :disabled="loading" @click="showAnswers(page)">刷新</button>
        </div>
      </template>
    </Drawer>
  </section>
</template>

<style scoped>
.poll { max-width: 780px; margin-block: 22px 8px; }
h2 { font-size: 15px; overflow-wrap: anywhere; }
.head, .actions, .response .row { font-size: 13px; }
.head { margin-bottom: 12px; }
fieldset { padding: 0; margin: 0; min-width: 0; border: 0; display: grid; gap: 5px; }
.option { display: grid; grid-template-columns: 16px minmax(0, 1fr) auto; gap: 6px 10px; align-items: center;
  padding: 9px 10px; border-radius: 6px; cursor: pointer; }
.option:not(.closed):hover { background: var(--surface-3); }
.option.closed { cursor: default; }
.option.chosen { background: var(--accent-soft); }
.option input { accent-color: var(--accent); width: 15px; height: 15px; margin: 0; }
.choice, .prompt, .response { overflow-wrap: anywhere; }
.count { color: var(--text-2); font-size: 12px; font-variant-numeric: tabular-nums; }
.track { grid-column: 2 / 4; background: var(--border); height: 5px; border-radius: 3px; }
.track span { display: block; height: 100%; background: var(--accent); border-radius: inherit; }
.prompt, .actions { margin-top: 16px; }
.visibility { color: var(--text-2); font-size: 12px; }
.response { padding: 16px 0; border-bottom: 1px solid var(--border); }
.answer { white-space: pre-wrap; margin-top: 6px; }
</style>
