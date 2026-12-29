<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { authRO } from '../store'
import Icon from './Icon.vue'

const props = defineProps({
  dark: { type: Boolean, default: false },
})
defineEmits(['toggle-theme', 'logout'])

const route = useRoute()
const user = computed(() => authRO.user)
const isAdmin = computed(() => user.value?.role === 'admin')
const mobileMenu = ref(false)
watch(() => route.fullPath, () => { mobileMenu.value = false })

const nav = computed(() => {
  const items = [
    { name: 'dashboard', label: '概览', icon: 'grid' },
    { name: 'tasks', label: '任务', icon: 'terminal' },
    { name: 'resources', label: '资源状态', icon: 'activity' },
    { name: 'reimbursements', label: '报账', icon: 'receipt' },
    { name: 'discussions', label: '讨论区', icon: 'inbox' },
  ]
  items.push({ name: 'sub2api', label: '共享LLM账号池', icon: 'key' })
  return items
})
const adminNav = [
  { name: 'admin-users', label: '用户管理', icon: 'users' },
  { name: 'admin-nodes', label: '节点管理', icon: 'server' },
  { name: 'admin-sub2api', label: '模型服务管理', icon: 'key' },
]

function isActive(name) {
  if (route.name === name) return true
  if (name === 'discussions' && route.name === 'discussion-detail') return true
  // 报账新建/详情也高亮“报账”
  if (name === 'reimbursements'
      && ['reimbursement-new', 'reimbursement-detail'].includes(route.name)) return true
  if (name === 'admin-sub2api' && route.name === 'admin-sub2api') return true
  return false
}
</script>

<template>
  <div class="shell" :class="{ 'compact-shell': ['tasks', 'resources', 'discussions', 'sub2api', 'admin-sub2api'].some(isActive) }">
    <aside class="sidebar" :class="{ expanded: mobileMenu }">
      <button class="mobile-nav btn btn-ghost" :aria-expanded="mobileMenu"
              @click="mobileMenu = !mobileMenu">
        <span>NeuOps</span>
        <span class="grow" />
        <span>导航</span>
        <Icon :name="mobileMenu ? 'close' : 'chevron-down'" />
      </button>
      <div class="brand">
        <div class="brand-mark">NO</div>
        <div>
          <div class="brand-name">NeuOps</div>
          <div class="brand-sub">节点任务与报账 · Master</div>
        </div>
      </div>

      <nav>
        <RouterLink v-for="item in nav" :key="item.name"
             class="nav-item" :class="{ active: isActive(item.name) }"
             :to="{ name: item.name }" @click="mobileMenu = false">
          <Icon :name="item.icon" :size="16" />
          <span>{{ item.label }}</span>
        </RouterLink>

        <div v-if="isAdmin" class="nav-section">管理</div>
        <div v-for="item in (isAdmin ? adminNav : [])" :key="item.name"
             class="nav-item" :class="{ active: isActive(item.name) }"
             @click="$router.push({ name: item.name })">
          <Icon :name="item.icon" :size="16" />
          <span>{{ item.label }}</span>
        </div>

        <div v-if="user" class="nav-item" @click="$router.push({ name: 'settings' })">
          <Icon name="settings" :size="16" />
          <span>设置</span>
        </div>
      </nav>

      <div class="sidebar-footer">
        <div v-if="user" class="row" style="margin-bottom:6px">
          <button class="btn btn-ghost btn-sm grow" @click="$emit('toggle-theme')">
            <Icon name="settings" :size="14" />
            <span>{{ dark ? '浅色模式' : '深色模式' }}</span>
          </button>
        </div>
        <div v-if="user" class="user-chip">
          <div class="user-avatar">{{ (user.username || '?').slice(0, 1) }}</div>
          <div class="user-meta">
            <div class="user-name ellipsis">{{ user.username }}</div>
            <div class="user-role">{{ user.role === 'admin' ? '管理员' : '用户' }}</div>
          </div>
          <button class="btn btn-ghost btn-icon" title="退出登录" @click="$emit('logout')">
            <Icon name="logout" :size="15" />
          </button>
        </div>
      </div>
    </aside>

    <main class="main">
      <slot />
    </main>
  </div>
</template>

<style scoped>
.sidebar { overflow-y: auto; }
.mobile-nav { display: none; }
:global(.compact-shell ~ .toast-stack) { top: auto; bottom: 18px; max-width: calc(100% - 36px); pointer-events: none; }
@media (max-width: 760px) {
  .compact-shell { display: block; }
  .compact-shell .sidebar { position: static; width: 100%; padding: 6px 12px; border: 0; border-bottom: 1px solid var(--border); }
  .compact-shell .mobile-nav { display: flex; padding: 7px 4px; }
  .mobile-nav span:first-child { color: var(--accent); font-weight: 700; font-size: 15px; }
  .compact-shell .brand, .compact-shell .sidebar:not(.expanded) nav,
  .compact-shell .sidebar:not(.expanded) .sidebar-footer { display: none; }
  .compact-shell .sidebar-footer { margin-top: 8px; }
  .compact-shell .main { margin: 0; width: 100%; padding: 18px 14px 36px; }
}
</style>
