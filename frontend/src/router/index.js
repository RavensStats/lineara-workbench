import { createRouter, createWebHistory } from 'vue-router'
import { loadSession } from '../state/session'
import { watch } from 'vue'
import { SCRIPT } from '../composables/useSiteConfig'
import { termsFor } from '../state/scriptTerms'

const routes = [
  { path: '/community', name: 'community', component: () => import('../views/CommunityView.vue'), meta: { title: 'Community' } },
  { path: '/community/:id', name: 'discussion', component: () => import('../views/DiscussionView.vue'), meta: { title: 'Discussion · Community' } },
  {
    path: '/',
    name: 'home',
    component: () => import('../views/HomeView.vue'),
    meta: { title: '' },
  },
  {
    path: '/tablet-demo',
    name: 'tablet-demo',
    component: () => import('../views/TabletDemoView.vue'),
    meta: { title: 'HT 13 demo' },
  },
  {
    path: '/tablet-reading',
    name: 'tablet-reading',
    component: () => import('../views/TabletReadingView.vue'),
    meta: { title: 'Tablet reading' },
  },
  {
    path: '/analysis',
    name: 'analysis',
    component: () => import('../views/AnalysisView.vue'),
    meta: { title: 'Read a tablet photo' },
  },
  { path: '/benchmarks', name: 'benchmarks', component: () => import('../views/BenchmarksView.vue'), meta: { title: 'Benchmarks' } },
  { path: '/profile/history', name: 'history', component: () => import('../views/HistoryView.vue'), meta: { title: 'History' } },
  { path: '/profile/history/:id', name: 'history-detail', component: () => import('../views/HistoryDetailView.vue'), meta: { title: 'Analysis · History' } },
  { path: '/review', name: 'review', component: () => import('../views/ReviewView.vue'), meta: { title: 'Review' } },
  { path: '/admin', name: 'admin', component: () => import('../views/AdminView.vue'), meta: { title: 'Admin' } },
  { path: '/box-sets/:id', name: 'box-set', component: () => import('../views/BoxSetView.vue'), meta: { title: 'Edition copy' } },
  { path: '/tablets/:slug/compare', name: 'compare', component: () => import('../views/CompareView.vue'), meta: { title: (to) => `Compare · ${to.params.slug}` } },
  { path: '/tutorials/:lesson?', name: 'tutorials', component: () => import('../views/TutorialsView.vue'), meta: { title: 'Tutorials' } },
  { path: '/queues', name: 'queues', component: () => import('../views/QueuesView.vue'), meta: { title: 'Work queues' } },
  { path: '/signs', name: 'signs', component: () => import('../views/SignsView.vue'), meta: { title: 'Signs' } },
  { path: '/signs/:sign', name: 'sign', component: () => import('../views/SignView.vue'), meta: { title: (to) => `${to.params.sign} · Signs` } },
  { path: '/editions/:id', name: 'edition', component: () => import('../views/EditionView.vue'), meta: { title: 'Edition' } },
  { path: '/tablets/:slug/merge', name: 'merge', component: () => import('../views/MergeView.vue'), meta: { title: (to) => `Merge · ${to.params.slug}` } },
  { path: '/tablets/:slug?', name: 'tablets', component: () => import('../views/TabletsView.vue'), meta: { title: (to) => (to.params.slug ? `${to.params.slug} · Tablets` : 'Tablets') } },
  { path: '/shared', name: 'shared', component: () => import('../views/SharedView.vue'), meta: { title: 'Shared with me' } },
  {
    path: '/login',
    name: 'login',
    component: () => import('../views/LoginView.vue'),
    meta: { title: 'Log in' },
  },
  {
    path: '/signup',
    name: 'signup',
    component: () => import('../views/SignupView.vue'),
    meta: { title: 'Sign up' },
  },
  { path: '/privacy', name: 'privacy', component: () => import('../views/PrivacyView.vue'), meta: { title: 'Privacy' } },
  {
    path: '/guidelines',
    name: 'guidelines',
    component: () => import('../views/GuidelinesView.vue'),
    meta: { title: 'Community guidelines' },
  },
  // Invite links (invite-only sign-up) say /register?invite=…: the sign-up page, which reads it.
  { path: '/register', name: 'register', component: () => import('../views/SignupView.vue'), meta: { title: 'Create an account' } },
  // One-time links an admin makes to set a new password: /reset-password?token=…
  { path: '/reset-password', name: 'reset-password', component: () => import('../views/ResetPasswordView.vue'), meta: { title: 'Reset your password' } },
  {
    path: '/profile',
    name: 'profile',
    component: () => import('../views/ProfileView.vue'),
    meta: { title: 'Profile' },
  },
  // Last: any other URL is a "Page not found", not a blank page.
  {
    path: '/:pathMatch(.*)*',
    name: 'not-found',
    component: () => import('../views/NotFoundView.vue'),
    meta: { title: 'Page not found' },
  },
]

/** The browser tab title for a route: "<page> · Linear A Workbench", or the site name alone
 * (the rune scripts' site name on a runes site). */
export function pageTitle(to) {
  const site = termsFor(SCRIPT.value).siteName
  const title = typeof to.meta?.title === 'function' ? to.meta.title(to) : to.meta?.title
  return title ? `${title} · ${site}` : site
}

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

router.afterEach((to) => {
  document.title = pageTitle(to)
})

// The script arrives with the site config, after the first page may have been titled.
watch(SCRIPT, () => {
  document.title = pageTitle(router.currentRoute.value)
})

export default router
