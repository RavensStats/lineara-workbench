import { afterEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import CommunityView from '../views/CommunityView.vue'
import DiscussionView from '../views/DiscussionView.vue'
import ProfileView from '../views/ProfileView.vue'
import { acceptSession, forgetSession, sessionUser } from '../state/session'
import { analysis } from './analysisFixture'

let wrapper
const owner = { user: { id: 7, username: 'owner', email: 'owner@ase3.com' }, csrf_token: 'csrf' }
const admin = { ...owner, user: { id: 9, username: 'boss', email: 'boss@ase3.com' }, admin: true }
const detail = {
  id: 3,
  analysis_id: 12,
  author_id: 7,
  author_username: 'owner',
  title: 'HT13 discussion',
  created_at: '2026-11-10T12:00:00Z',
  image_url: '/api/community/discussions/3/image',
  image_public: false,
  result: analysis,
}
const mine = {
  id: 1,
  discussion_id: 3,
  author_id: 7,
  author_username: 'owner',
  created_at: detail.created_at,
  body: 'My reading',
}
const theirs = { ...mine, id: 2, author_id: 8, author_username: 'reader', body: 'Their reading' }
const removed = {
  ...mine,
  id: 5,
  author_id: null,
  author_username: null,
  body: '',
  removed: 'moderator',
  removed_text: 'Removed by a moderator.',
}
const ok = (data, status = 200) => ({ ok: true, status, json: async () => data })

afterEach(() => {
  wrapper?.unmount()
  forgetSession()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function render(component, path, routes) {
  const router = createRouter({ history: createMemoryHistory(), routes })
  await router.push(path)
  await router.isReady()
  wrapper = mount({ template: '<RouterView />' }, { global: { plugins: [router] } })
  await flushPromises()
  return router
}

const discussionRoutes = [
  { path: '/community', component: { template: '<p>Community</p>' } },
  { path: '/community/:id', component: DiscussionView },
  { path: '/login', component: { template: '<p>Login</p>' } },
]

function discussionFetch(session, comments) {
  return vi.fn(async (url, options) => {
    if (url === '/api/users/me') return ok(session)
    if (options?.method === 'DELETE')
      return {
        ok: true,
        status: 204,
        json: async () => {
          throw new Error('empty')
        },
      }
    return ok(url.endsWith('/comments') ? comments : detail)
  })
}

it('shows removed comments as a placeholder, without author or text', async () => {
  vi.stubGlobal('fetch', discussionFetch(owner, [removed]))
  await render(DiscussionView, '/community/3', discussionRoutes)
  expect(wrapper.get('[data-testid="removed-comment"]').text()).toContain('Removed by a moderator.')
  expect(wrapper.text()).toContain('logged-in members only')
})

it('lets an author delete their own comment and not others’', async () => {
  acceptSession(owner)
  const fetch = discussionFetch(owner, [{ ...mine }, { ...theirs }])
  vi.stubGlobal('fetch', fetch)
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  await render(DiscussionView, '/community/3', discussionRoutes)
  const deletes = wrapper.findAll('button').filter((b) => b.text() === 'Delete')
  expect(deletes).toHaveLength(1)
  expect(wrapper.findAll('button').some((b) => b.text() === 'Remove')).toBe(false)
  await deletes[0].trigger('click')
  await flushPromises()
  expect(fetch).toHaveBeenCalledWith(
    '/api/community/discussions/3/comments/1',
    expect.objectContaining({ method: 'DELETE', headers: { 'X-CSRF-Token': 'csrf' } }),
  )
  expect(wrapper.get('[data-testid="removed-comment"]').text()).toContain('Deleted by its author.')
  expect(wrapper.text()).not.toContain('My reading')
})

it('asks before deleting and does nothing when cancelled', async () => {
  acceptSession(owner)
  const fetch = discussionFetch(owner, [{ ...mine }])
  vi.stubGlobal('fetch', fetch)
  vi.spyOn(window, 'confirm').mockReturnValue(false)
  await render(DiscussionView, '/community/3', discussionRoutes)
  await wrapper
    .findAll('button')
    .find((b) => b.text() === 'Delete')
    .trigger('click')
  await flushPromises()
  expect(fetch).not.toHaveBeenCalledWith(
    expect.anything(),
    expect.objectContaining({ method: 'DELETE' }),
  )
})

it('lets an admin remove anyone’s comment and the discussion', async () => {
  acceptSession(admin)
  const fetch = discussionFetch(admin, [{ ...theirs }])
  vi.stubGlobal('fetch', fetch)
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  const router = await render(DiscussionView, '/community/3', discussionRoutes)
  await wrapper
    .findAll('button')
    .find((b) => b.text() === 'Remove')
    .trigger('click')
  await flushPromises()
  expect(wrapper.get('[data-testid="removed-comment"]').text()).toContain('Removed by a moderator.')
  await wrapper
    .findAll('button')
    .find((b) => b.text() === 'Remove discussion')
    .trigger('click')
  await flushPromises()
  expect(fetch).toHaveBeenCalledWith(
    '/api/community/discussions/3',
    expect.objectContaining({ method: 'DELETE' }),
  )
  expect(router.currentRoute.value.path).toBe('/community')
})

it('offers to log in when the community is for members only', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({
      ok: false,
      status: 401,
      json: async () => ({ detail: 'Log in to read the community pages.' }),
    })),
  )
  await render(DiscussionView, '/community/3', discussionRoutes)
  expect(wrapper.get('[role="alert"]').text()).toBe('Log in to read the community pages.')
  expect(wrapper.get('a[href="/login?redirect=/community/3"]').text()).toBe('Log in')
})

it('asks visitors to log in on the community list when it is for members only', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({
      ok: false,
      status: 401,
      json: async () => ({ detail: 'Log in to read the community pages.' }),
    })),
  )
  await render(CommunityView, '/community', [
    { path: '/community', component: CommunityView },
    { path: '/login', component: { template: '<p>Login</p>' } },
  ])
  expect(wrapper.get('[role="alert"]').text()).toBe('Log in to read the community pages.')
  expect(wrapper.get('a[href="/login?redirect=/community"]').text()).toBe('Log in')
  expect(wrapper.findAll('button').some((b) => b.text() === 'Try again')).toBe(false)
})

const profileRoutes = [
  { path: '/', component: { template: '<p>Home</p>' } },
  { path: '/profile', component: ProfileView },
  { path: '/login', component: { template: '<p>Login</p>' } },
  { path: '/profile/history', component: { template: '<p>History</p>' } },
]

it('deletes the account only with the password and an explicit confirmation', async () => {
  let answer = {
    ok: false,
    status: 403,
    json: async () => ({ detail: 'The password is not correct.' }),
  }
  const fetch = vi.fn(async (url, options) =>
    url === '/api/users/me' && options?.method === 'DELETE' ? answer : ok(owner),
  )
  vi.stubGlobal('fetch', fetch)
  const router = await render(ProfileView, '/profile', profileRoutes)
  await wrapper
    .findAll('button')
    .find((b) => b.text() === 'Delete my account…')
    .trigger('click')
  // The profile also has the change-password form: work inside the deletion section.
  const section = () => wrapper.get('[aria-labelledby="delete-account-title"]')
  const submit = wrapper.findAll('button').find((b) => b.text() === 'Delete my account')
  await section().get('input[type="password"]').setValue('wrong')
  expect(submit.attributes('disabled')).toBeDefined()
  await section().get('input[type="checkbox"]').setValue(true)
  await section().get('form').trigger('submit')
  await flushPromises()
  expect(section().get('[role="alert"]').text()).toBe('The password is not correct.')
  expect(fetch).toHaveBeenCalledWith(
    '/api/users/me',
    expect.objectContaining({
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf' },
      body: JSON.stringify({ password: 'wrong' }),
    }),
  )
  answer = { ok: true, status: 204, json: async () => null }
  await section().get('input[type="password"]').setValue('right')
  await section().get('form').trigger('submit')
  await flushPromises()
  expect(router.currentRoute.value.fullPath).toBe('/?account=deleted')
  expect(sessionUser.value).toBe(null)
})
