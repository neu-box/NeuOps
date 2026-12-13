<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '../../../shared/ui/Icon.vue'
import { formatTime, formatTimeShort } from '../../../shared/format'
import { setPolling } from '../../../shared/composables/polling'
import NewDiscussion from '../components/NewDiscussion.vue'
import { listDiscussions } from '../api'

const filters = { all: '全部', open: '进行中', closed: '已关闭', mine: '我发起的' }
const types = { single: '单选', multiple: '多选', text: '填空' }
const route = useRoute()
const router = useRouter()
const query = ref('')
const status = computed(() => Object.hasOwn(filters, route.query.status) ? route.query.status : 'all')
const page = computed(() => Math.max(1, Number.parseInt(route.query.page, 10) || 1))
const listing = ref(null)
const pages = computed(() => listing.value ? Math.ceil(listing.value.total / listing.value.page_size) : 0)
const error = ref('')
const creating = ref(false)
let sequence = 0
let stop

function filter(next = status.value, number = 1) {
  router.replace({ name: 'discussions', query: {
    status: next === 'all' ? undefined : next,
    q: query.value.trim() || undefined,
    page: number === 1 ? undefined : number,
  } })
}

async function load() {
  const seq = ++sequence
  try {
    const result = await listDiscussions({ status: status.value, q: route.query.q || '', page: page.value })
    if (seq !== sequence) return
    listing.value = result
    error.value = ''
    if (page.value > 1 && !result.items.length) filter(status.value, Math.max(1, pages.value))
  } catch (e) {
    if (seq === sequence) error.value = e.message
  }
}

watch(() => route.query, () => {
  query.value = String(route.query.q || '')
  listing.value = null
  error.value = ''
  load()
}, { immediate: true })
onMounted(() => { stop = setPolling(load, 30000) })
onBeforeUnmount(() => { sequence++; stop?.() })
</script>

<template>
  <section class="board">
    <header class="page-head">
      <h1 class="page-title">讨论区</h1>
      <div class="page-actions">
        <button class="btn btn-primary" @click="creating = true"><Icon name="plus" />发起讨论</button>
      </div>
    </header>
    <div class="tools">
      <div class="tabs" role="group" aria-label="筛选讨论">
        <button v-for="(label, key) in filters" :key="key" class="tab"
                :class="{ active: status === key }" :aria-pressed="status === key"
                @click="filter(key)">{{ label }}</button>
      </div>
      <form class="search" @submit.prevent="filter()">
        <input v-model="query" type="search" class="input" aria-label="搜索讨论" maxlength="120"
               placeholder="搜索标题或正文" @search="filter()">
        <button class="btn btn-icon btn-ghost" title="搜索" aria-label="搜索"><Icon name="search" /></button>
      </form>
    </div>
    <div v-if="error" class="row text-danger" role="alert">
      {{ error }} <button class="btn btn-sm" @click="load">重试</button>
    </div>
    <div v-if="!listing && !error" class="empty-state">加载中…</div>
    <template v-if="listing">
      <div v-if="!listing.items.length" class="empty-state">
        <Icon name="inbox" :size="30" />
        <div>{{ route.query.q ? '没有找到匹配的讨论' : '暂无讨论' }}</div>
        <button v-if="route.query.q || status !== 'all'" class="btn btn-ghost btn-sm"
                @click="query = ''; filter('all')">清除筛选</button>
      </div>
      <div v-else class="threads">
        <RouterLink v-for="item in listing.items" :key="item.id" class="thread"
                    :to="{ name: 'discussion-detail', params: { id: item.id }, query: route.query }">
          <div class="grow">
            <div class="row wrap title">
              <span v-if="item.pinned" class="badge queued"><Icon name="star" :size="12" />置顶</span>
              <span class="badge" :class="item.closed_at ? 'neutral' : 'completed'">
                {{ item.closed_at ? '已关闭' : '进行中' }}
              </span>
              <h2>{{ item.title }}</h2>
            </div>
            <div v-if="item.excerpt" class="excerpt ellipsis">{{ item.excerpt }}</div>
            <div class="meta">
              <span>{{ item.author }}</span>
              <time :title="formatTime(item.created_at)">{{ formatTimeShort(item.created_at) }}</time>
              <span v-if="item.deadline && !item.closed_at" class="row">
                <Icon name="clock" :size="13" />{{ formatTimeShort(item.deadline) }} 截止
              </span>
            </div>
          </div>
          <div class="counts">
            <span v-if="item.poll_type !== 'none'" class="poll-count">
              <span v-if="item.voted" class="voted"><Icon name="check" :size="14" />已参与</span>
              {{ types[item.poll_type] }} · {{ item.participant_count }} 人
            </span>
            <span>{{ item.comment_count }} 条评论</span>
            <Icon name="chevron-right" :size="15" />
          </div>
        </RouterLink>
      </div>
      <div v-if="pages > 1" class="row pager">
        <button class="btn btn-sm" :disabled="page <= 1" @click="filter(status, page - 1)">上一页</button>
        {{ page }} / {{ pages }}
        <button class="btn btn-sm" :disabled="page >= pages" @click="filter(status, page + 1)">下一页</button>
      </div>
    </template>
    <NewDiscussion v-model="creating" />
  </section>
</template>

<style scoped>
.board { max-width: 1120px; }
.tools, .counts, .meta, .poll-count, .voted { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.tools { justify-content: space-between; margin-bottom: 16px; }
.search { position: relative; width: min(300px, 100%); }
.search input { padding: 7px 38px 7px 11px; }
.search button { position: absolute; right: 4px; top: 50%; transform: translateY(-50%); }
.threads { background: var(--surface); border-block: 1px solid var(--border); }
.thread { display: flex; align-items: center; gap: 16px; color: var(--text); padding: 18px 16px; }
.thread + .thread { border-top: 1px solid var(--border); }
.thread:hover { background: var(--surface-2); text-decoration: none; }
.thread:hover h2, .voted { color: var(--accent); }
.title h2 { font-size: 15px; overflow-wrap: anywhere; }
.excerpt { font-size: 13px; margin-top: 5px; color: var(--text-2); }
.meta, .counts, .pager { color: var(--text-2); font-size: 12px; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.meta { margin-top: 7px; gap: 5px 12px; }
.meta .row, .voted { gap: 4px; }
.pager { margin-top: 16px; justify-content: center; }
@media (max-width: 950px) {
  .thread { align-items: stretch; flex-direction: column; padding: 14px 12px; gap: 6px; }
  .counts > .icon { margin-left: auto; }
  .tab { padding: 6px 10px; }
  .tabs { flex-wrap: wrap; }
  .search { width: 100%; }
}
</style>
