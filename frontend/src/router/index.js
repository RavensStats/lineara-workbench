import { createRouter, createWebHistory } from 'vue-router'
import { loadSession } from '../state/session'

const routes = [
  { path: '/community', name: 'community', component: () => import('../views/CommunityView.vue') },
  { path: '/community/:id', name: 'discussion', component: () => import('../views/DiscussionView.vue') },
  {
    path: '/',
    name: 'home',
    component: () => import('../views/HomeView.vue'),
  },
  {
    path: '/tablet-demo',
    name: 'tablet-demo',
    component: () => import('../views/TabletDemoView.vue'),
  },
  {
    path: '/tablet-reading',
    name: 'tablet-reading',
    component: () => import('../views/TabletReadingView.vue'),
  },
  {
    path: '/analysis',
    name: 'analysis',
    component: () => import('../views/AnalysisView.vue'),
  },
  { path: '/benchmarks', name: 'benchmarks', component: () => import('../views/BenchmarksView.vue') },
  { path: '/profile/history', name: 'history', component: () => import('../views/HistoryView.vue') },
  { path: '/profile/history/:id', name: 'history-detail', component: () => import('../views/HistoryDetailView.vue') },
  { path: '/review', name: 'review', component: () => import('../views/ReviewView.vue') },
  { path: '/admin', name: 'admin', component: () => import('../views/AdminView.vue') },
  { path: '/box-sets/:id', name: 'box-set', component: () => import('../views/BoxSetView.vue') },
  { path: '/tablets/:slug/compare', name: 'compare', component: () => import('../views/CompareView.vue') },
  { path: '/tutorials/:lesson?', name: 'tutorials', component: () => import('../views/TutorialsView.vue') },
  { path: '/queues', name: 'queues', component: () => import('../views/QueuesView.vue') },
  { path: '/signs', name: 'signs', component: () => import('../views/SignsView.vue') },
  { path: '/signs/:sign', name: 'sign', component: () => import('../views/SignView.vue') },
  { path: '/editions/:id', name: 'edition', component: () => import('../views/EditionView.vue') },
  { path: '/tablets/:slug/merge', name: 'merge', component: () => import('../views/MergeView.vue') },
  { path: '/tablets/:slug?', name: 'tablets', component: () => import('../views/TabletsView.vue') },
  { path: '/shared', name: 'shared', component: () => import('../views/SharedView.vue') },
  {
    path: '/login',
    name: 'login',
    component: () => import('../views/LoginView.vue'),
  },
  {
    path: '/signup',
    name: 'signup',
    component: () => import('../views/SignupView.vue'),
  },
  // Invite links (invite-only sign-up) say /register?invite=…: the sign-up page, which reads it.
  { path: '/register', name: 'register', component: () => import('../views/SignupView.vue') },
  // One-time links an admin makes to set a new password: /reset-password?token=…
  { path: '/reset-password', name: 'reset-password', component: () => import('../views/ResetPasswordView.vue') },
  {
    path: '/profile',
    name: 'profile',
    component: () => import('../views/ProfileView.vue'),
  },
]


const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: routes,
})

router.beforeEach(async (to) => {
  if (to.path === '/analysis' || to.path === '/review' || to.path === '/admin' || to.path.startsWith('/box-sets/') || to.path === '/shared' || to.path.startsWith('/profile')) {
    try {
      await loadSession()
    } catch (error) {
      if (error.status === 401) return { path: '/login', query: { redirect: to.fullPath } }
      // Let the page display a retryable error if the server is unavailable.
    }
  }
})

export default router
