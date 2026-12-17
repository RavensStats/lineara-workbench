// Public site settings from GET /api/config, fetched once per page load: whether anyone may
// register (`open`) or registering needs an invite (`invite`). Until the answer arrives, or if
// it fails, the site behaves as `open`; the server still refuses a registration it does not allow.
import { ref } from 'vue'

export const REGISTRATION_MODE = ref('open')
let loading = null

export function loadSiteConfig() {
  loading ??= fetch('/api/config', { cache: 'no-store' })
    .then((response) => (response.ok ? response.json() : null))
    .then((config) => {
      if (config?.registration_mode === 'invite' || config?.registration_mode === 'open') {
        REGISTRATION_MODE.value = config.registration_mode
      }
    })
    .catch(() => {})
  return loading
}

export function useSiteConfig() {
  return { registrationMode: REGISTRATION_MODE, ready: loadSiteConfig() }
}

// Tests: start from a known answer without fetching, or forget it to fetch again.
export function setSiteConfig(config) {
  REGISTRATION_MODE.value = config.registration_mode
  loading = Promise.resolve()
}

export function forgetSiteConfig() {
  REGISTRATION_MODE.value = 'open'
  loading = null
}
