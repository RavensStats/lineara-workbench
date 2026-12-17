import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import router, { pageTitle } from '../router'
import { contactEmail, REPOSITORY_URL, sourceLink } from '../state/siteInfo'

const SHA = '0123456789abcdef0123456789abcdef01234567'

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.resetModules()
})

describe('Source link', () => {
  it('points at the exact deployed commit when the build knows it', () => {
    expect(
      sourceLink({ VITE_SOURCE_URL: 'https://github.com/o/r/', VITE_SOURCE_COMMIT: SHA }),
    ).toEqual({ href: `https://github.com/o/r/tree/${SHA}`, commit: SHA.slice(0, 12) })
  })

  it('falls back to the repository without a usable commit', () => {
    expect(sourceLink({})).toEqual({ href: REPOSITORY_URL, commit: '' })
    expect(sourceLink({ VITE_SOURCE_COMMIT: 'unknown' })).toEqual({
      href: REPOSITORY_URL,
      commit: '',
    })
    expect(
      sourceLink({ VITE_SOURCE_URL: 'https://example.org/src', VITE_SOURCE_COMMIT: '' }).href,
    ).toBe('https://example.org/src')
  })

  it('reads the contact address only when it looks like one', () => {
    expect(contactEmail({ VITE_CONTACT_EMAIL: ' team@example.org ' })).toBe('team@example.org')
    expect(contactEmail({ VITE_CONTACT_EMAIL: 'not an address' })).toBe('')
    expect(contactEmail({})).toBe('')
  })
})

async function mountFooter(env = {}) {
  for (const [key, value] of Object.entries(env)) vi.stubEnv(key, value)
  const { default: AppFooter } = await import('../components/AppFooter.vue')
  const memory = createRouter({
    history: createMemoryHistory(),
    routes: [{ path: '/:p(.*)*', component: { template: '<p/>' } }],
  })
  return mount(AppFooter, { global: { plugins: [memory] } })
}

describe('Footer', () => {
  it('links to privacy, guidelines, contact and the running source, and credits SigLA', async () => {
    const wrapper = await mountFooter({
      VITE_SOURCE_URL: 'https://github.com/RavensStats/lineara-workbench',
      VITE_SOURCE_COMMIT: SHA,
      VITE_CONTACT_EMAIL: 'team@example.org',
    })
    expect(wrapper.get('a[href="/privacy"]').text()).toBe('Privacy')
    expect(wrapper.get('a[href="/guidelines"]').text()).toBe('Community guidelines')
    expect(wrapper.get('[data-testid="footer-contact"]').attributes('href')).toBe(
      'mailto:team@example.org',
    )
    const source = wrapper.get('[data-testid="footer-source"]')
    expect(source.attributes('href')).toBe(
      `https://github.com/RavensStats/lineara-workbench/tree/${SHA}`,
    )
    expect(source.text()).toContain(SHA.slice(0, 12))
    const credit = wrapper.get('[data-testid="footer-sigla"]')
    expect(credit.text()).toContain('SigLA')
    expect(credit.text()).toContain('CC BY-NC-SA 4.0')
    expect(credit.text()).toContain('adapted')
  })

  it('hides Contact when no address is configured and still offers the source', async () => {
    const wrapper = await mountFooter({
      VITE_SOURCE_URL: '',
      VITE_SOURCE_COMMIT: '',
      VITE_CONTACT_EMAIL: '',
    })
    expect(wrapper.find('[data-testid="footer-contact"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="footer-source"]').attributes('href')).toBe(REPOSITORY_URL)
  })
})

describe('Page titles and unknown URLs', () => {
  it('gives every route a title that names the page and the site', () => {
    for (const route of router.getRoutes()) {
      expect(route.meta, route.path).toHaveProperty('title')
    }
    expect(pageTitle(router.resolve('/'))).toBe('Linear A Workbench')
    expect(pageTitle(router.resolve('/signs'))).toBe('Signs · Linear A Workbench')
    expect(pageTitle(router.resolve('/tablets/HT-13'))).toBe('HT-13 · Tablets · Linear A Workbench')
    expect(pageTitle(router.resolve('/privacy'))).toBe('Privacy · Linear A Workbench')
  })

  it('sends an unknown URL to the not-found page, not a blank one', () => {
    expect(router.resolve('/does-not-exist/at/all').name).toBe('not-found')
    expect(router.resolve('/tablets').name).toBe('tablets')
  })

  it('sets the document title on navigation and renders a heading on the 404 page', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({ ok: false, status: 401, json: async () => ({}) })),
    )
    await router.push('/nowhere')
    await router.isReady()
    expect(document.title).toBe('Page not found · Linear A Workbench')
    const { default: NotFoundView } = await import('../views/NotFoundView.vue')
    const wrapper = mount(NotFoundView, { global: { plugins: [router] } })
    expect(wrapper.get('main h1').text()).toBe('Page not found')
    expect(wrapper.text()).toContain('/nowhere')
    expect(wrapper.find('a[href="/tablets"]').exists()).toBe(true)
  })
})

describe('Information pages', () => {
  it('lists the data, the services used, deletion and what awaits the data protection office', async () => {
    vi.stubEnv('VITE_CONTACT_EMAIL', 'team@example.org')
    const { default: PrivacyView } = await import('../views/PrivacyView.vue')
    const wrapper = mount(PrivacyView, { global: { plugins: [router] } })
    expect(wrapper.get('h1').text()).toBe('Privacy notice')
    const data = wrapper.get('[data-testid="privacy-data"]').text()
    for (const item of ['email address', 'Tablet photos', 'EXIF', 'invite request', 'IP address']) {
      expect(data).toContain(item)
    }
    const processors = wrapper.get('[data-testid="privacy-processors"]').text()
    for (const name of ['Oracle', 'GitHub', 'Brevo', 'UptimeRobot'])
      expect(processors).toContain(name)
    expect(wrapper.text()).toContain('former-member')
    expect(wrapper.text()).toContain('to be confirmed with the university’s data protection office')
    expect(wrapper.get('[data-testid="privacy-contact"]').attributes('href')).toBe(
      'mailto:team@example.org',
    )
  })

  it('says a contact address is still to come when none is set', async () => {
    vi.stubEnv('VITE_CONTACT_EMAIL', '')
    const { default: PrivacyView } = await import('../views/PrivacyView.vue')
    const wrapper = mount(PrivacyView, { global: { plugins: [router] } })
    expect(wrapper.find('[data-testid="privacy-contact"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="privacy-contact-missing"]').exists()).toBe(true)
  })

  it('states the community guidelines and how to report', async () => {
    vi.stubEnv('VITE_CONTACT_EMAIL', 'team@example.org')
    const { default: GuidelinesView } = await import('../views/GuidelinesView.vue')
    const wrapper = mount(GuidelinesView, { global: { plugins: [router] } })
    expect(wrapper.get('h1').text()).toBe('Community guidelines')
    expect(wrapper.text()).toContain('personal data')
    expect(wrapper.get('[data-testid="guidelines-contact"]').attributes('href')).toBe(
      'mailto:team@example.org',
    )
  })
})

describe('Landing page', () => {
  it('says what the site is and offers browsing and an invite request to visitors', async () => {
    const { default: HomeView } = await import('../views/HomeView.vue')
    const wrapper = mount(HomeView, { global: { plugins: [router] } })
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('Linear A Workbench')
    expect(wrapper.text()).toContain('undeciphered script')
    expect(wrapper.text()).not.toContain('Group 3')
    expect(wrapper.get('a[href="/tablets"]').text()).toBe('Browse tablets')
    expect(wrapper.get('[data-testid="home-request-invite"]').attributes('href')).toBe('/signup')
  })

  it('speaks of runes, and offers no Linear A corpus, on a runes site', async () => {
    // Modules are reset after each test: set the config in the copies the page imports.
    const { setSiteConfig } = await import('../composables/useSiteConfig')
    const { pageTitle: freshTitle } = await import('../router')
    setSiteConfig({ registration_mode: 'invite', script: 'younger_futhark' })
    const { default: HomeView } = await import('../views/HomeView.vue')
    const wrapper = mount(HomeView, { global: { plugins: [router] } })
    await flushPromises()
    expect(wrapper.get('h1').text()).toBe('Runes Workbench')
    expect(wrapper.text()).toContain('Younger Futhark')
    expect(wrapper.text()).not.toContain('Linear A')
    expect(wrapper.text()).not.toContain('HT 13')
    expect(wrapper.find('a[href="/tablets"]').exists()).toBe(false)
    expect(freshTitle(router.resolve('/signs'))).toBe('Signs · Runes Workbench')
  })
})
