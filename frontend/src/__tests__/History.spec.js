import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import HistoryView from '../views/HistoryView.vue'
import HistoryDetailView from '../views/HistoryDetailView.vue'
import { analysis } from './analysisFixture'
import { loginDestination } from '../state/session'

let wrapper
const metadata = { id: 12, filename: 'tablet.png', format: 'PNG', size_bytes: 2048, created_at: '2026-11-10T12:00:00Z', result_schema_version: 1 }
afterEach(() => { wrapper?.unmount(); vi.unstubAllGlobals() })
async function render(path = '/profile/history', stubs = {}) {
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: '/profile/history', component: HistoryView },
    { path: '/profile/history/:id', component: HistoryDetailView },
    { path: '/profile', component: { template: '<p>Profile</p>' } },
    { path: '/analysis', component: { template: '<p>Analyze</p>' } },
    { path: '/login', component: { template: '<p>Login</p>' } },
  ] })
  await router.push(path)
  await router.isReady()
  wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router], stubs } })
  await flushPromises()
  return router
}
it('loads rows and opens the saved result without uploading or running inference', async () => {
  const fetch = vi.fn(async (url) => ({ ok: true, json: async () => url.includes('?')
    ? { items: [metadata], next_cursor: null }
    : { ...metadata, result: analysis } }))
  vi.stubGlobal('fetch', fetch)
  const router = await render()
  const row = wrapper.get('a[href="/profile/history/12"]')
  expect(row.text()).toContain('tablet.png')
  expect(row.text()).toContain('PNG · 2.0 KiB')
  expect(row.classes()).toContain('hover:bg-bar')
  expect(row.classes()).toContain('focus-visible:bg-bar')
  await row.trigger('click')
  await flushPromises()
  expect(router.currentRoute.value.path).toBe('/profile/history/12')
  expect(wrapper.text()).toContain(analysis.symbol_interpretation)
  expect(wrapper.text()).toContain('83%')
  expect(wrapper.find('img').exists()).toBe(false)
  expect(wrapper.get('[data-testid="verdict"]').text()).toContain('off by ½')
  expect(fetch.mock.calls.every(([url]) => url.startsWith('/api/users/me/analyses'))).toBe(true)
})
it('paginates without replacing previous rows', async () => {
  const fetch = vi.fn().mockResolvedValueOnce({ ok: true, json: async () => ({ items: [metadata], next_cursor: 'next=' }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ items: [{ ...metadata, id: 11, filename: 'older.jpg' }], next_cursor: null }) })
  vi.stubGlobal('fetch', fetch)
  await render()
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(fetch.mock.calls[1][0]).toContain('cursor=next%3D')
  expect(wrapper.findAll('li')).toHaveLength(2)
  expect(wrapper.find('button').exists()).toBe(false)
})
it('offers a first upload for an empty history', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ items: [], next_cursor: null }) }))
  await render()
  expect(wrapper.text()).toContain('No analyses yet')
  expect(wrapper.get('a[href="/analysis"]').exists()).toBe(true)
})
it('shows loading and allows retrying errors', async () => {
  let resolve
  const fetch = vi.fn().mockReturnValueOnce(new Promise((done) => { resolve = done }))
  vi.stubGlobal('fetch', fetch)
  await render()
  expect(wrapper.get('[role="status"]').text()).toContain('Loading')
  resolve({ ok: false, status: 503 })
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('could not be loaded')
  fetch.mockResolvedValue({ ok: true, json: async () => ({ items: [], next_cursor: null }) })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
})
it.each(['/profile/history', '/profile/history/12'])('redirects an expired session from %s', async (path) => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 401 }))
  const router = await render(path)
  expect(router.currentRoute.value.path).toBe('/login')
  expect(router.currentRoute.value.query.redirect).toBe(path)
})
it('falls back to the saved results when the kept image cannot be loaded', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ ...metadata, image_url: '/api/analysis/12/image', result: analysis }) })))
  await render('/profile/history/12')
  await wrapper.get('[data-testid="history-image"] img').trigger('error')
  expect(wrapper.find('[data-testid="history-image"]').exists()).toBe(false)
  expect(wrapper.text()).toContain('The image could not be loaded')
  expect(wrapper.text()).toContain(analysis.symbol_interpretation)
})
it('opens the corrected copy from a saved analysis', async () => {
  const fetch = vi.fn(async (url) => url === '/api/box-sets'
    ? { ok: true, status: 201, json: async () => ({ id: 5 }) }
    : url === '/api/users/me' ? { ok: true, json: async () => ({ user: { id: 1 }, csrf_token: 'csrf' }) }
      : { ok: true, json: async () => ({ ...metadata, image_url: '/api/analysis/12/image', result: { ...analysis, trained: true } }) })
  vi.stubGlobal('fetch', fetch)
  const router = await render('/profile/history/12')
  router.addRoute({ path: '/box-sets/:id', component: { template: '<p>Editor</p>' } })
  await wrapper.get('[data-testid="correct-boxes"]').trigger('click')
  await flushPromises()
  const [, options] = fetch.mock.calls.find(([url]) => url === '/api/box-sets')
  expect(JSON.parse(options.body)).toEqual({ analysis_id: 12 })
  expect(router.currentRoute.value.path).toBe('/box-sets/5')
})
it('offers to draw the boxes by hand when no trained reader read the image', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, json: async () => ({ ...metadata, image_url: '/api/analysis/12/image', result: { ...analysis, trained: false } }) })))
  await render('/profile/history/12')
  expect(wrapper.get('[data-testid="correct-boxes"]').text()).toBe('Draw the boxes')
})
it('does not expose a missing or foreign result', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404 }))
  await render('/profile/history/12')
  expect(wrapper.get('[role="alert"]').text()).toBe('Analysis not found.')
  expect(wrapper.text()).not.toContain('tablet.png')
})
it('restricts post-login destinations to local paths', () => {
  expect(loginDestination({ query: { redirect: '/profile/history/12' } })).toBe('/profile/history/12')
  for (const redirect of ['https://example.com', '//example.com', '/\\example.com']) {
    expect(loginDestination({ query: { redirect } })).toBe('/profile')
  }
})


it('opens a symbol discussion from saved boxes without needing a stored crop', async () => {
  const saved = { ...metadata, result: analysis, image_url: '/api/analysis/12/image' }
  vi.stubGlobal('fetch', vi.fn(async (url) => ({ ok: true, json: async () => url.endsWith('/comments') ? [] : saved })))
  await render('/profile/history/12', { SymbolDiscussionDialog: {
    props: ['analysisId', 'symbol', 'filename'],
    template: '<div data-testid="symbol-dialog">{{ analysisId }} / {{ symbol.id }} / {{ filename }}</div>',
  } })
  await wrapper.findAll('[data-testid="sign-box"]')[0].trigger('mouseenter')
  await wrapper.get('[data-testid="sign-card"] button').trigger('click')
  expect(wrapper.get('[data-testid="symbol-dialog"]').text()).toBe(`12 / ${analysis.signs[0].id} / tablet.png`)
})
