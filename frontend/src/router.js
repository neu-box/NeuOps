import { createRouter, createWebHistory } from 'vue-router'
import { auth, fetchMe } from './shared/store'
import LoginView from './features/auth/pages/LoginView.vue'
import DashboardView from './features/dashboard/pages/DashboardView.vue'
import ResourcesView from './features/nodes/pages/ResourcesView.vue'
import TasksView from './features/tasks/pages/TasksView.vue'
import TaskLogView from './features/tasks/pages/TaskLogView.vue'
import ReimbursementsView from './features/reimbursements/pages/ReimbursementsView.vue'
import ReimbursementDetailView from './features/reimbursements/pages/ReimbursementDetailView.vue'
import DiscussionsView from './features/discussions/pages/DiscussionsView.vue'
import DiscussionDetailView from './features/discussions/pages/DiscussionDetailView.vue'
import SettingsView from './features/auth/pages/SettingsView.vue'
import AdminUsersView from './features/users/pages/AdminUsersView.vue'
import AdminNodesView from './features/nodes/pages/AdminNodesView.vue'
import Sub2ApiView from './features/llm/pages/Sub2ApiView.vue'
import AdminSub2ApiView from './features/llm/pages/AdminSub2ApiView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: LoginView, meta: { public: true } },
    { path: '/', name: 'dashboard', component: DashboardView },
    { path: '/tasks', name: 'tasks', component: TasksView },
    { path: '/resources', name: 'resources', component: ResourcesView },
    { path: '/tasks/:nodeId/:taskId/log', name: 'task-log', component: TaskLogView },
    { path: '/reimbursements', name: 'reimbursements', component: ReimbursementsView },
    { path: '/reimbursements/new', name: 'reimbursement-new', component: ReimbursementDetailView },
    { path: '/reimbursements/:id', name: 'reimbursement-detail', component: ReimbursementDetailView },
    { path: '/discussions', name: 'discussions', component: DiscussionsView },
    { path: '/discussions/:id', name: 'discussion-detail', component: DiscussionDetailView },
    { path: '/sub2api', name: 'sub2api', component: Sub2ApiView, meta: { sub2api: true } },
    { path: '/settings', name: 'settings', component: SettingsView },
    { path: '/admin/users', name: 'admin-users', component: AdminUsersView, meta: { admin: true } },
    { path: '/admin/nodes', name: 'admin-nodes', component: AdminNodesView, meta: { admin: true } },
    { path: '/admin/sub2api', name: 'admin-sub2api', component: AdminSub2ApiView, meta: { admin: true } },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

let checking = null

router.beforeEach(async (to) => {
  // 登录页：已登录则回首页
  if (to.name === 'login') {
    if (auth.user) return { path: '/' }
    return true
  }

  if (!auth.checked) {
    if (!checking) checking = fetchMe().finally(() => { checking = null })
    await checking
  }

  if (!auth.user) {
    return { name: 'login', query: { next: to.fullPath } }
  }
  if (to.meta.admin && auth.user.role !== 'admin') {
    return { name: 'dashboard' }
  }
  return true
})

router.afterEach((to) => {
  const titles = {
    dashboard: '概览', tasks: '任务', resources: '资源状态', 'task-log': '任务日志',
    reimbursements: '报账', 'reimbursement-new': '新建报账',
    discussions: '讨论区', 'discussion-detail': '讨论详情',
    'reimbursement-detail': '报账详情', settings: '设置', sub2api: '共享LLM账号池',
    'admin-users': '用户管理', 'admin-nodes': '节点管理',
    'admin-sub2api': '模型服务管理',
  }
  const t = titles[to.name]
  document.title = t ? `NeuOps — ${t}` : 'NeuOps'
})

export { router }
