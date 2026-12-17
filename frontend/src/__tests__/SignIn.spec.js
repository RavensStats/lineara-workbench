// Sign-in hardening: changing your password, admin reset links, setting a password with a
// reset link, and the username rules at sign-up.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import AdminView from '../views/AdminView.vue'
import ProfileView from '../views/ProfileView.vue'
import ResetPasswordView from '../views/ResetPasswordView.vue'
import SignupView from '../views/SignupView.vue'
import { forgetSiteConfig, setSiteConfig } from '../composables/useSiteConfig'
import { forgetSession, sessionUser } from '../state/session'

let wrapper

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  forgetSession()
  forgetSiteConfig()
  vi.unstubAllGlobals()
})

const json = (body, status = 200) =>
  Promise.resolve({ ok: status < 400, status, json: async () => body })

const SESSION = {
  user: { id: 1, username: 'ada', email: 'ada@example.org' },
  csrf_token: 'csrf',
  reviewer: false,
  admin: true,
}

function stubServer(routes) {
  const fetch = vi.fn((url, options = {}) => {
    const key = `${options.method ?? 'GET'} ${url}`
    if (routes[key]) return routes[key](options)
    if (url === '/api/users/me') return json(SESSION)
    return json({ detail: `unexpected ${key}` }, 500)
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

async function render(path) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/profile', component: ProfileView },
      { path: '/admin', component: AdminView },
      { path: '/reset-password', component: ResetPasswordView },
      { path: '/signup', component: SignupView },
      { path: '/:other(.*)', component: { template: '<p>Other</p>' } },
    ],
  })
  await router.push(path)
  await router.isReady()
  wrapper = mount(
    { template: '<RouterView />' },
    { global: { plugins: [router] }, attachTo: document.body },
  )
  await flushPromises()
  return router
}

const sent = (fetch, url) => {
  const call = fetch.mock.calls.find(([called]) => called === url)
  return { options: call[1], body: call[1].body ? JSON.parse(call[1].body) : null }
}

async function fill(values) {
  for (const [testid, value] of Object.entries(values))
    await wrapper.get(`[data-testid="${testid}"]`).setValue(value)
}

describe('Changing your password', () => {
  it('sends the current and new password with the CSRF token and takes the new session', async () => {
    const fetch = stubServer({
      'POST /api/users/me/password': () => json({ ...SESSION, csrf_token: 'rotated' }),
    })
    await render('/profile')
    await fill({
      'password-current': 'old-password',
      'password-new': 'a-new-password',
      'password-repeat': 'a-new-password',
    })
    await wrapper.get('[data-testid="change-password"]').trigger('submit')
    await flushPromises()
    const { options, body } = sent(fetch, '/api/users/me/password')
    expect(body).toEqual({ current_password: 'old-password', new_password: 'a-new-password' })
    expect(options.headers['X-CSRF-Token']).toBe('csrf')
    expect(wrapper.get('[data-testid="password-done"]').attributes('role')).toBe('status')
    expect(wrapper.get('[data-testid="password-current"]').element.value).toBe('')
    expect(sessionUser.value.id).toBe(1)
  })

  it('checks that the new passwords match before sending', async () => {
    const fetch = stubServer({})
    await render('/profile')
    await fill({
      'password-current': 'old-password',
      'password-new': 'a-new-password',
      'password-repeat': 'another-password',
    })
    await wrapper.get('[data-testid="change-password"]').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[data-testid="password-error"]').text()).toContain('do not match')
    expect(fetch.mock.calls.some(([url]) => url === '/api/users/me/password')).toBe(false)
  })

  it('says when the current password is wrong', async () => {
    stubServer({ 'POST /api/users/me/password': () => json({ detail: 'no' }, 403) })
    await render('/profile')
    await fill({
      'password-current': 'guess',
      'password-new': 'a-new-password',
      'password-repeat': 'a-new-password',
    })
    await wrapper.get('[data-testid="change-password"]').trigger('submit')
    await flushPromises()
    const error = wrapper.get('[data-testid="password-error"]')
    expect(error.attributes('role')).toBe('alert')
    expect(error.text()).toBe('Your current password is not correct.')
  })
})

describe('Admin reset links', () => {
  it('makes a one-time link for a user and offers to copy it', async () => {
    const writeText = vi.fn().mockResolvedValue()
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const fetch = stubServer({
      'GET /api/admin/users?q=&limit=50&offset=0': () =>
        json({
          items: [
            {
              id: 1,
              username: 'ada',
              email: 'ada@example.org',
              admin: true,
              reviewer: false,
              reviewer_from_env: false,
            },
            {
              id: 2,
              username: 'bob',
              email: 'bob@example.org',
              admin: false,
              reviewer: false,
              reviewer_from_env: false,
            },
          ],
          total: 2,
        }),
      'POST /api/admin/users/2/password-reset': () =>
        json({ link: '/reset-password?token=secret', expires_at: '2026-12-18T10:00:00Z' }, 201),
    })
    await render('/admin')
    const buttons = wrapper.findAll('[data-testid="reset-make"]')
    expect(buttons[1].attributes('aria-label')).toBe('Make a password reset link for bob')
    await buttons[1].trigger('click')
    await flushPromises()
    expect(sent(fetch, '/api/admin/users/2/password-reset').options.headers['X-CSRF-Token']).toBe(
      'csrf',
    )
    const panel = wrapper.get('[data-testid="reset-link"]')
    expect(panel.text()).toContain('bob')
    const link = wrapper.get('[data-testid="reset-link-url"]').element.value
    expect(link).toBe(`${window.location.origin}/reset-password?token=secret`)
    await wrapper.get('[data-testid="reset-copy"]').trigger('click')
    await flushPromises()
    expect(writeText).toHaveBeenCalledWith(link)
  })
})

describe('Setting a password with a reset link', () => {
  it('checks the link in a request body, then sets the password', async () => {
    const fetch = stubServer({
      'POST /api/users/password-reset/check': () => json({ username: 'ada' }),
      'POST /api/users/password-reset': () =>
        Promise.resolve({ ok: true, status: 204, json: async () => null }),
    })
    await render('/reset-password?token=secret')
    const check = sent(fetch, '/api/users/password-reset/check')
    expect(check.body).toEqual({ token: 'secret' })
    expect(check.options.headers['X-Requested-With']).toBe('ASE')
    expect(wrapper.get('[data-testid="reset-username"]').text()).toBe('ada')
    await fill({ 'reset-new': 'brand-new-password', 'reset-repeat': 'brand-new-password' })
    await wrapper.get('[data-testid="reset-form"]').trigger('submit')
    await flushPromises()
    expect(sent(fetch, '/api/users/password-reset').body).toEqual({
      token: 'secret',
      new_password: 'brand-new-password',
    })
    expect(wrapper.get('[data-testid="reset-done"]').attributes('role')).toBe('status')
  })

  it('explains a link that is not valid, or missing', async () => {
    stubServer({ 'POST /api/users/password-reset/check': () => json({ detail: 'no' }, 404) })
    await render('/reset-password?token=used')
    expect(wrapper.get('[data-testid="reset-invalid"]').attributes('role')).toBe('alert')
    wrapper.unmount()
    const fetch = stubServer({})
    await render('/reset-password')
    expect(wrapper.find('[data-testid="reset-invalid"]').exists()).toBe(true)
    expect(fetch.mock.calls.some(([url]) => url.includes('password-reset'))).toBe(false)
  })
})

describe('Usernames at sign-up', () => {
  it('describes the rules and shows the reason the server gives', async () => {
    setSiteConfig({ registration_mode: 'open' })
    stubServer({
      'POST /api/users/register': () =>
        json(
          {
            detail: [
              {
                loc: ['body', 'username'],
                msg: 'Value error, This username is reserved. Please choose another.',
              },
            ],
          },
          422,
        ),
    })
    await render('/signup')
    const username = wrapper.get('input[name="username"]')
    expect(username.attributes('aria-describedby')).toBe('signup-username-hint')
    expect(username.attributes('maxlength')).toBe('64')
    expect(wrapper.get('#signup-username-hint').text()).toContain('3 to 64')
    await username.setValue('admin')
    await wrapper.get('input[name="email"]').setValue('new@example.org')
    await wrapper.get('input[name="password"]').setValue('long-enough-pw')
    await wrapper.get('form').trigger('submit')
    await flushPromises()
    expect(wrapper.get('[role="alert"]').text()).toBe(
      'This username is reserved. Please choose another.',
    )
  })
})
