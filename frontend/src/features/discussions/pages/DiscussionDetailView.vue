<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { authRO, toast } from '../../../shared/store'
import { formatTime } from '../../../shared/format'
import { setPolling } from '../../../shared/composables/polling'
import Icon from '../../../shared/ui/Icon.vue'
import Modal from '../../../shared/ui/Modal.vue'
import Poll from '../components/Poll.vue'
import { closeDiscussion, deleteDiscussion, getDiscussion, pinDiscussion,
  postComment, removeComment, saveVote } from '../api'

const route = useRoute()
const router = useRouter()
const admin = computed(() => authRO.user?.role === 'admin')
const item = ref(null)
const manager = computed(() => admin.value || item.value?.mine)
const back = computed(() => ({ name: 'discussions', query: route.query }))
const error = ref('')
const comment = ref('')
const closing = ref(false)
const conclusion = ref('')
const page = ref(1)
const pages = computed(() => item.value ? Math.ceil(item.value.comment_count / item.value.page_size) : 0)
const busy = ref(false)
let seq = 0
let stop
let deadlineTimer

async function load(number = page.value) {
  const current = ++seq
  try {
    const data = await getDiscussion(route.params.id, number)
    if (current !== seq) return
    const last = Math.max(1, Math.ceil(data.comment_count / data.page_size))
    if (number > last) return load(last)
    page.value = number
    item.value = data
    error.value = ''
    if (data.conclusion) closing.value = false
    clearTimeout(deadlineTimer)
    if (!data.closed_at && data.deadline) {
      const delay = data.deadline * 1000 - Date.now()
      if (delay > 0 && delay < 15000) deadlineTimer = setTimeout(refresh, delay + 100)
    }
  } catch (e) {
    if (current !== seq) return
    error.value = e.message
    if (e.status === 404) item.value = null
  }
}

function refresh() {
  if (!busy.value && !item.value?.closed_at) return load()
}

watch(() => route.params.id, id => {
  if (!id) return
  item.value = null
  comment.value = conclusion.value = error.value = ''
  closing.value = busy.value = false
  page.value = 1
  load()
}, { immediate: true })
onMounted(() => { stop = setPolling(refresh, 10000) })
onBeforeUnmount(() => { ++seq; stop?.(); clearTimeout(deadlineTimer) })

async function update(action, message, done) {
  if (busy.value || !item.value) return
  const id = item.value.id
  const current = ++seq
  busy.value = true
  try {
    await action(id)
    if (current !== seq) return
    done?.()
    toast(message, 'success')
    await load()
  } catch (e) {
    if (current !== seq) return
    toast(e.message, 'error')
    if ([404, 409].includes(e.status)) await load()
  } finally {
    if (id === route.params.id) busy.value = false
  }
}

function vote(data, saved) {
  update(id => saveVote(id, data), item.value.voted ? '已更新投票' : '已提交', saved)
}
function reply() {
  if (!comment.value.trim()) return
  update(id => postComment(id, comment.value.trim()), '评论已发布', () => {
    comment.value = ''
    page.value = 1
  })
}
function removeReply(cid) {
  if (window.confirm('确定删除这条评论？')) update(id => removeComment(id, cid), '评论已删除')
}
function close() {
  update(id => closeDiscussion(id, conclusion.value.trim()), '讨论已关闭', () => { closing.value = false })
}
function pin() {
  const pinned = !item.value.pinned
  update(id => pinDiscussion(id, pinned), pinned ? '讨论已置顶' : '已取消置顶')
}
async function remove() {
  if (busy.value || !window.confirm('删除后，讨论、全部投票和评论都无法恢复。确定删除？')) return
  const id = item.value.id
  busy.value = true
  ++seq
  try {
    await deleteDiscussion(id)
    if (id !== route.params.id) return
    toast('讨论已删除', 'success')
    await router.replace(back.value)
  } catch (e) {
    toast(e.message, 'error')
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="detail">
    <header class="page-head row wrap">
      <RouterLink class="row back" :to="back"><Icon name="chevron-right" :size="15" />讨论区</RouterLink>
      <span class="spacer" />
      <div v-if="item" class="row wrap">
        <button class="btn btn-ghost btn-icon" title="刷新" aria-label="刷新" :disabled="busy" @click="load()">
          <Icon name="refresh" />
        </button>
        <button v-if="admin" class="btn btn-sm" :disabled="busy" @click="pin">
          <Icon name="star" :size="14" />{{ item.pinned ? '取消置顶' : '置顶' }}
        </button>
        <button v-if="manager && !item.conclusion" class="btn btn-sm" :disabled="busy" @click="closing = true">
          {{ item.closed_at ? '补充结论' : '关闭讨论' }}
        </button>
        <button v-if="admin" class="btn btn-danger btn-icon" aria-label="删除讨论" title="删除讨论"
                :disabled="busy" @click="remove"><Icon name="trash" :size="15" /></button>
      </div>
    </header>
    <p v-if="error" class="row text-danger" role="alert">
      {{ error }}<button class="btn btn-sm" :disabled="busy" @click="load()">重试</button>
    </p>
    <div v-else-if="!item" class="empty-state">加载中…</div>
    <template v-if="item">
      <article class="subject">
        <div class="row wrap info">
          <span v-if="item.pinned" class="badge queued">置顶</span>
          <span class="badge" :class="item.closed_at ? 'neutral' : 'completed'">
            {{ item.closed_at ? '已关闭' : '进行中' }}
          </span>
          <span>{{ item.author }} 发起</span>
          <time>{{ formatTime(item.created_at) }}</time>
          <span v-if="item.closed_at || item.deadline" class="row">
            <Icon name="clock" :size="13" />
            {{ formatTime(item.closed_at || item.deadline) }} {{ item.closed_at ? '关闭' : '截止' }}
          </span>
        </div>
        <h1 class="page-title">{{ item.title }}</h1>
        <div v-if="item.body" class="prose">{{ item.body }}</div>
        <div v-if="item.conclusion" class="conclusion">
          <h2>讨论结论</h2>
          <div class="prose">{{ item.conclusion }}</div>
        </div>
        <Poll v-if="item.poll_type !== 'none'" :key="item.id" :item="item"
              :manager="manager" :busy="busy" @vote="vote" />
      </article>
      <section class="comments">
        <h2>评论 <span>{{ item.comment_count }}</span></h2>
        <form v-if="!item.closed_at" @submit.prevent="reply">
          <textarea v-model="comment" class="textarea" rows="3" maxlength="2000" required
                    aria-label="评论" placeholder="发表你的看法…" :disabled="busy" />
          <div class="row">
            <span class="spacer" />
            <button class="btn btn-primary btn-sm" :disabled="busy || !comment.trim()">发表评论</button>
          </div>
        </form>
        <p v-if="!item.comment_count" class="text-2">暂无评论</p>
        <article v-for="c in item.comments" :key="c.id" class="comment">
          <div class="row wrap info">
            <b>{{ c.author }}</b>
            <span v-if="c.author === item.author" class="badge neutral">发起人</span>
            <time>{{ formatTime(c.created_at) }}</time>
            <span class="spacer" />
            <button v-if="c.mine || admin" class="btn btn-ghost btn-icon" aria-label="删除评论"
                    title="删除评论" :disabled="busy" @click="removeReply(c.id)"><Icon name="trash" :size="14" /></button>
          </div>
          <div class="prose">{{ c.body }}</div>
        </article>
        <div v-if="pages > 1" class="row pager">
          <button class="btn btn-sm" :disabled="page <= 1 || busy" @click="load(page - 1)">上一页</button>
          {{ page }} / {{ pages }}
          <button class="btn btn-sm" :disabled="page >= pages || busy" @click="load(page + 1)">下一页</button>
        </div>
      </section>
      <Modal v-model="closing" :title="item.closed_at ? '补充结论' : '关闭讨论'" :closable="!busy">
        <p v-if="!item.closed_at" class="warning">关闭后无法再投票或发表评论，已有内容和统计将保留。</p>
        <label class="field">
          <span class="field-label">讨论结论{{ item.closed_at ? '' : '（选填）' }}</span>
          <textarea v-model="conclusion" rows="4" class="textarea" maxlength="3000" :disabled="busy" />
        </label>
        <template #footer>
          <button class="btn" :disabled="busy" @click="closing = false">取消</button>
          <button class="btn btn-primary" :disabled="busy || (!!item.closed_at && !conclusion.trim())"
                  @click="close">{{ item.closed_at ? '发布结论' : '确认关闭' }}</button>
        </template>
      </Modal>
    </template>
  </div>
</template>

<style scoped>
.detail { max-width: 1000px; overflow-wrap: anywhere; }
.back { gap: 3px; color: var(--text-2); }
.back .icon { transform: rotate(180deg); }
.subject, .comments { background: var(--surface); padding: 22px 24px; border-top: 1px solid var(--border); }
.info { font-size: 12px; color: var(--text-2); gap: 6px 12px; }
.info .row { gap: 4px; }
.page-title { margin-top: 12px; }
.prose { white-space: pre-wrap; line-height: 1.75; margin-top: 8px; }
h2 { font-size: 15px; }
h2 span { margin-left: 4px; color: var(--text-2); font-weight: 400; }
.conclusion { margin-top: 18px; background: var(--success-soft); padding: 12px 16px; border-left: 3px solid var(--success); }
.conclusion h2 { color: var(--success); font-size: 14px; }
.comments form { margin: 14px 0; }
.comments textarea { display: block; margin-bottom: 8px; }
.comment { padding: 14px 0; border-top: 1px solid var(--border); }
.comment b { color: var(--text); font-size: 13px; }
.pager { justify-content: center; }
.warning { margin: 0 0 12px; color: var(--text-2); }
@media (max-width: 760px) {
  .subject, .comments { padding: 16px 12px; }
  .page-head { gap: 6px; }
}
</style>
