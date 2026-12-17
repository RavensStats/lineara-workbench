// Public site settings from GET /api/config, fetched once per page load: whether anyone may
// register (`open`) or registering needs an invite (`invite`), the script signs are named in
// (`linear_a`, or a rune script such as `younger_futhark`) and whether a sign reader reads uploads.
// Until the answer arrives, or if it fails, the site behaves as an open Linear A site with a
// reader; the server still refuses what it does not allow.
import { ref } from 'vue'

export const REGISTRATION_MODE = ref('open')
export const SCRIPT = ref('linear_a')
export const READER = ref(true)
let loading = null

export function loadSiteConfig() {
  loading ??= fetch('/api/config', { cache: 'no-store' })
    .then((response) => (response.ok ? response.json() : null))
    .then((config) => {
      if (config?.registration_mode === 'invite' || config?.registration_mode === 'open') {
        REGISTRATION_MODE.value = config.registration_mode
      }
      if (typeof config?.script === 'string' && config.script) SCRIPT.value = config.script
      if (typeof config?.reader === 'boolean') READER.value = config.reader
    })
    .catch(() => {})
  return loading
}

export function useSiteConfig() {
  return {
    registrationMode: REGISTRATION_MODE,
    script: SCRIPT,
    reader: READER,
    ready: loadSiteConfig(),
  }
}

// Tests: start from a known answer without fetching, or forget it to fetch again.
export function setSiteConfig(config) {
  REGISTRATION_MODE.value = config.registration_mode
  SCRIPT.value = config.script ?? 'linear_a'
  READER.value = config.reader ?? SCRIPT.value === 'linear_a'
  loading = Promise.resolve()
}

export function forgetSiteConfig() {
  REGISTRATION_MODE.value = 'open'
  SCRIPT.value = 'linear_a'
  READER.value = true
  loading = null
}
