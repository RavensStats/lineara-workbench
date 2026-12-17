// Invite-only sign-up: the registration mode, requesting an invite, registering with an invite
// link and the admin's Invites panel.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import LoginView from '../views/LoginView.vue'
import SignupView from '../views/SignupView.vue'
import AdminView from '../views/AdminView.vue'
import InvitesPanel from '../components/admin/InvitesPanel.vue'
import {
  REGISTRATION_MODE,
  forgetSiteConfig,
  loadSiteConfig,
  setSiteConfig,
} from '../composables/useSiteConfig'
import { forgetSession } from '../state/session'

let wrapper

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  forgetSession()
  vi.unstubAllGlobals()
})

const json = (body, status = 200) =>
  Promise.resolve({ ok: status < 400, status, json: async () => body })

const ADMIN = {
  user: { id: 1, username: 'dev', email: 'dev@ase3.com' },
  csrf_token: 'csrf',
  reviewer: true,
  admin: true,
}

function stubServer(routes) {
  const fetch = vi.fn((url, options = {}) => {
    const key = `${options.method ?? 'GET'} ${url}`
    if (url === '/api/users/me') return json(ADMIN)
    return routes[key] ? routes[key](options) : json({ detail: `unexpected ${key}` }, 500)
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

async function render(path, component = null) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/login', component: LoginView },
      { path: '/signup', component: SignupView },
      { path: '/register', component: SignupView },
      { path: '/admin', component: AdminView },
      { path: '/:other(.*)', component: { template: '<p>Other</p>' } },
    ],
  })
  await router.push(path)
  await router.isReady()
  wrapper = mount(component ?? { template: '<RouterView />' }, {
    global: { plugins: [router] },
    attachTo: document.body,
  })
  await flushPromises()
  return router
}

const body = (fetch, url) => JSON.parse(fetch.mock.calls.find(([called]) => called === url)[1].body)

describe('Site settings', () => {
  it('fetches /api/config once and falls back to open sign-up', async () => {
    forgetSiteConfig()
    const fetch = vi.fn(() => json({ registration_mode: 'invite' }))
    vi.stubGlobal('fetch', fetch)
    await Promise.all([loadSiteConfig(), loadSiteConfig()])
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(fetch.mock.calls[0][0]).toBe('/api/config')
    expect(REGISTRATION_MODE.value).toBe('invite')

    forgetSiteConfig()
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')))
    await loadSiteConfig()
    expect(REGISTRATION_MODE.value).toBe('open')
  })
})

describe('Requesting an invite', () => {
  it('links the login page to sign-up while sign-up is open', async () => {
    stubServer({})
    await render('/login')
    expect(wrapper.get('[data-testid="signup-link"]').attributes('href')).toBe('/signup')
    expect(wrapper.find('[data-testid="request-invite-open"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Request an invite')
  })

  it('offers a request form on the login page, with a hidden honeypot', async () => {
    setSiteConfig({ registration_mode: 'invite' })
    const fetch = stubServer({
      'POST /api/invites/requests': () => json({ message: 'Request received.' }, 202),
    })
    await render('/login')
    expect(wrapper.find('[data-testid="request-invite-form"]').exists()).toBe(false)
    await wrapper.get('[data-testid="request-invite-open"]').trigger('click')
    const form = wrapper.get('[data-testid="request-invite-form"]')
    const honeypot = form.get('[data-testid="request-invite-website"]')
    expect(honeypot.attributes('tabindex')).toBe('-1')
    expect(honeypot.element.closest('[aria-hidden="true"]')).not.toBeNull()
    await form.get('input[name="name"]').setValue(' Ada ')
    await form.get('input[name="email"]').setValue('ada@example.org')
    await form.get('textarea[name="reason"]').setValue('Linear A tablets')
    await form.trigger('submit')
    await flushPromises()
    expect(body(fetch, '/api/invites/requests')).toEqual({
      name: 'Ada',
      email: 'ada@example.org',
      reason: 'Linear A tablets',
      website: '',
    })
    const [, options] = fetch.mock.calls.find(([url]) => url === '/api/invites/requests')
    expect(options.headers['X-Requested-With']).toBe('ASE')
    expect(wrapper.get('[data-testid="request-invite-done"]').text()).toBe('Request received.')
    expect(wrapper.find('[data-testid="request-invite-form"]').exists()).toBe(false)
  })

  it.each([
    [{ detail: 'Too many requests. Try again later.' }, 'Too many requests. Try again later.'],
    [{ detail: 'Requests are paused. Please try again later.' }, 'Requests are paused'],
  ])('explains a 429 (%o)', async (answer, message) => {
    setSiteConfig({ registration_mode: 'invite' })
    stubServer({ 'POST /api/invites/requests': () => json(answer, 429) })
    await render('/login')
    await wrapper.get('[data-testid="request-invite-open"]').trigger('click')
    const form = wrapper.get('[data-testid="request-invite-form"]')
    await form.get('input[name="name"]').setValue('Ada')
    await form.get('input[name="email"]').setValue('ada@example.org')
    await form.trigger('submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="request-invite-error"]').text()).toContain(message)
    expect(wrapper.find('[data-testid="request-invite-done"]').exists()).toBe(false)
  })
})

describe('Registering with an invite', () => {
  const TOKEN = 'tok_en-123'

  it('checks the link first, then fills in its email and sends the invite', async () => {
    setSiteConfig({ registration_mode: 'invite' })
    const fetch = stubServer({
      'POST /api/invites/check': () => json({ email: 'ada@example.org' }),
      'POST /api/users/register': () =>
        json({ id: 2, email: 'ada@example.org', username: 'ada' }, 201),
    })
    const router = await render(`/register?invite=${TOKEN}`)
    // The token is checked in the request body, never in an API URL.
    expect(body(fetch, '/api/invites/check')).toEqual({ token: TOKEN })
    expect(fetch.mock.calls.some(([url]) => url.includes(TOKEN))).toBe(false)
    const email = wrapper.get('input[name="email"]')
    expect(email.element.value).toBe('ada@example.org')
    expect(email.attributes('readonly')).toBeDefined()
    await wrapper.get('input[name="username"]').setValue('ada')
    await wrapper.get('input[name="password"]').setValue('secret')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(body(fetch, '/api/users/register')).toEqual({
      username: 'ada',
      password: 'secret',
      email: 'ada@example.org',
      invite: TOKEN,
    })
    expect(router.currentRoute.value.path).toBe('/login')
    expect(wrapper.get('[data-testid="registered"]').text()).toContain('account was created')
  })

  it('explains too many registrations', async () => {
    stubServer({ 'POST /api/users/register': () => json({ detail: 'Too many' }, 429) })
    await render('/signup')
    await wrapper.get('input[name="email"]').setValue('ada@example.org')
    await wrapper.get('input[name="username"]').setValue('ada')
    await wrapper.get('input[name="password"]').setValue('secret-password')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('Too many attempts')
  })

  it('explains an invalid link and offers to request an invite', async () => {
    setSiteConfig({ registration_mode: 'invite' })
    stubServer({ 'POST /api/invites/check': () => json({ detail: 'Not valid' }, 404) })
    await render(`/register?invite=${TOKEN}`)
    expect(wrapper.find('input[name="password"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="invite-invalid"]').text()).toContain(
      'This invite link is not valid',
    )
    await wrapper.get('[data-testid="request-invite-open"]').trigger('click')
    expect(wrapper.find('[data-testid="request-invite-form"]').exists()).toBe(true)
  })

  it('asks for an invite when there is no link', async () => {
    setSiteConfig({ registration_mode: 'invite' })
    const fetch = stubServer({})
    await render('/signup')
    expect(wrapper.get('[data-testid="invite-invalid"]').text()).toContain('by invitation')
    expect(fetch).not.toHaveBeenCalled()
  })

  it('shows the server reason when a registration is refused', async () => {
    setSiteConfig({ registration_mode: 'invite' })
    stubServer({
      'POST /api/invites/check': () => json({ email: 'ada@example.org' }),
      'POST /api/users/register': () =>
        json({ detail: 'This invite link is not valid. It may have been used.' }, 403),
    })
    await render(`/signup?invite=${TOKEN}`)
    await wrapper.get('input[name="username"]').setValue('ada')
    await wrapper.get('input[name="password"]').setValue('secret')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toContain('It may have been used')
  })

  it('ignores an invite while sign-up is open', async () => {
    const fetch = stubServer({ 'POST /api/users/register': () => json({ id: 2 }, 201) })
    await render(`/signup?invite=${TOKEN}`)
    const email = wrapper.get('input[name="email"]')
    expect(email.attributes('readonly')).toBeUndefined()
    await email.setValue('ada@example.org')
    await wrapper.get('input[name="username"]').setValue('ada')
    await wrapper.get('input[name="password"]').setValue('secret')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(body(fetch, '/api/users/register')).not.toHaveProperty('invite')
    expect(fetch.mock.calls.some(([url]) => url.startsWith('/api/invites/'))).toBe(false)
  })
})

describe('Invites panel', () => {
  const REQUEST = {
    id: 4,
    name: 'Ada',
    email: 'ada@example.org',
    reason: 'Linear A',
    status: 'pending',
    created_at: '2026-12-01T10:00:00Z',
  }
  const invite = (id, email, status = 'active') => ({
    id,
    email,
    status,
    created_at: '2026-12-01T10:00:00Z',
    expires_at: '2026-12-08T10:00:00Z',
    used_by: status === 'used' ? 'ada' : null,
  })
  const made = (id, email, link = '/register?invite=secret') => ({
    invite: invite(id, email),
    link,
    emailed: false,
  })

  it('is on the admin page only while sign-up is by invitation', async () => {
    stubServer({ 'GET /api/admin/users?q=&limit=50&offset=0': () => json({ items: [], total: 0 }) })
    await render('/admin')
    expect(wrapper.find('[data-testid="invites"]').exists()).toBe(false)
    wrapper.unmount()

    setSiteConfig({ registration_mode: 'invite' })
    stubServer({
      'GET /api/admin/users?q=&limit=50&offset=0': () => json({ items: [], total: 0 }),
      'GET /api/admin/invite-requests?status=pending': () => json({ items: [] }),
      'GET /api/admin/invites?status=active': () => json({ items: [] }),
    })
    await render('/admin')
    expect(wrapper.find('[data-testid="invites"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="invite-requests-none"]').text()).toContain('No requests')
  })

  it('approves a request and shows the link to copy', async () => {
    const writeText = vi.fn().mockResolvedValue()
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    let pending = [REQUEST]
    const fetch = stubServer({
      'GET /api/admin/invite-requests?status=pending': () => json({ items: pending }),
      'GET /api/admin/invites?status=active': () =>
        json({ items: pending.length ? [] : [invite(9, 'ada@example.org')] }),
      'POST /api/admin/invite-requests/4/approve': () => {
        pending = []
        return json({ request: { ...REQUEST, status: 'approved' }, invite: made(9, REQUEST.email) })
      },
    })
    await render('/admin', InvitesPanel)
    const rows = wrapper.findAll('[data-testid="invite-request"]')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('ada@example.org')
    expect(rows[0].text()).toContain('Linear A')
    await rows[0].get('[data-testid="invite-approve"]').trigger('click')
    await flushPromises()
    const [, options] = fetch.mock.calls.find(
      ([url]) => url === '/api/admin/invite-requests/4/approve',
    )
    expect(options.method).toBe('POST')
    expect(options.headers['X-CSRF-Token']).toBe('csrf')
    const link = wrapper.get('[data-testid="invite-link-url"]').element.value
    expect(link).toBe(`${window.location.origin}/register?invite=secret`)
    await wrapper.get('[data-testid="invite-copy"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(link)
    expect(wrapper.get('[data-testid="invite-copy"]').text()).toBe('Copied')
    expect(wrapper.findAll('[data-testid="invite-request"]')).toHaveLength(0)
    expect(wrapper.findAll('[data-testid="invite-row"]')).toHaveLength(1)
  })

  it('rejects a request', async () => {
    let pending = [REQUEST]
    const fetch = stubServer({
      'GET /api/admin/invite-requests?status=pending': () => json({ items: pending }),
      'GET /api/admin/invites?status=active': () => json({ items: [] }),
      'POST /api/admin/invite-requests/4/reject': () => {
        pending = []
        return json({ request: { ...REQUEST, status: 'rejected' }, invite: null })
      },
    })
    await render('/admin', InvitesPanel)
    await wrapper.get('[data-testid="invite-reject"]').trigger('click')
    await flushPromises()
    expect(fetch.mock.calls.some(([url]) => url === '/api/admin/invite-requests/4/reject')).toBe(
      true,
    )
    expect(wrapper.find('[data-testid="invite-link"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="invite-requests-none"]').exists()).toBe(true)
  })

  it('marks a request whose email has an account, and approving it makes no link', async () => {
    let pending = [{ ...REQUEST, has_account: true }]
    stubServer({
      'GET /api/admin/invite-requests?status=pending': () => json({ items: pending }),
      'GET /api/admin/invites?status=active': () => json({ items: [] }),
      'POST /api/admin/invite-requests/4/approve': () => {
        pending = []
        return json({ request: { ...REQUEST, status: 'approved' }, invite: null })
      },
    })
    await render('/admin', InvitesPanel)
    expect(wrapper.get('[data-testid="invite-request-has-account"]').text()).toContain(
      'Already has an account',
    )
    await wrapper.get('[data-testid="invite-approve"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-testid="invite-link"]').exists()).toBe(false)
    const note = wrapper.get('[data-testid="invites-note"]')
    expect(note.attributes('role')).toBe('status')
    expect(note.text()).toContain('already has an account')
  })

  it('creates an invite link for an email address', async () => {
    const fetch = stubServer({
      'GET /api/admin/invite-requests?status=pending': () => json({ items: [] }),
      'GET /api/admin/invites?status=active': () => json({ items: [] }),
      'POST /api/admin/invites': () =>
        json(made(3, 'bob@example.org', 'https://site.example/register?invite=x'), 201),
    })
    await render('/admin', InvitesPanel)
    await wrapper.get('[data-testid="invite-email"]').setValue(' bob@example.org ')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(body(fetch, '/api/admin/invites')).toEqual({ email: 'bob@example.org' })
    expect(wrapper.get('[data-testid="invite-link"]').text()).toContain('bob@example.org')
    expect(wrapper.get('[data-testid="invite-link-url"]').element.value).toBe(
      'https://site.example/register?invite=x',
    )
  })

  it('lists invites by state and revokes an active one', async () => {
    let active = [invite(5, 'eve@example.org')]
    const fetch = stubServer({
      'GET /api/admin/invite-requests?status=pending': () => json({ items: [] }),
      'GET /api/admin/invites?status=active': () => json({ items: active }),
      'GET /api/admin/invites?status=used': () =>
        json({ items: [invite(6, 'ada@example.org', 'used')] }),
      'POST /api/admin/invites/5/revoke': () => {
        active = []
        return Promise.resolve({ ok: true, status: 204, json: async () => null })
      },
    })
    await render('/admin', InvitesPanel)
    expect(wrapper.get('[data-testid="invite-status"]').text()).toBe('active')
    await wrapper.get('[data-testid="invite-revoke"]').trigger('click')
    await flushPromises()
    expect(fetch.mock.calls.some(([url]) => url === '/api/admin/invites/5/revoke')).toBe(true)
    expect(wrapper.get('[data-testid="invites-none"]').text()).toContain('No active invites')
    await wrapper.get('[data-testid="invite-state"]').setValue('used')
    await flushPromises()
    expect(wrapper.get('[data-testid="invite-status"]').text()).toBe('used by ada')
    expect(wrapper.find('[data-testid="invite-revoke"]').exists()).toBe(false)
  })

  it('shows an error the server gives', async () => {
    stubServer({
      'GET /api/admin/invite-requests?status=pending': () => json({ items: [] }),
      'GET /api/admin/invites?status=active': () => json({ items: [] }),
      'POST /api/admin/invites': () => json({ detail: 'Invite storage is unavailable.' }, 503),
    })
    await render('/admin', InvitesPanel)
    await wrapper.get('[data-testid="invite-email"]').setValue('bob@example.org')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="invites-error"]').text()).toBe(
      'Invite storage is unavailable.',
    )
  })
})
