// Runs before every test file: shared caches and per-browser preferences start empty in each test.
import { afterEach, beforeEach } from 'vitest'
import { forgetCatalogue } from './composables/useCatalogue'
import { setSiteConfig } from './composables/useSiteConfig'
import { RECENT_TABLETS, SHOW_ACTIVITY } from './state/preferences'

// Sign-up is open unless a test says otherwise, so components do not fetch /api/config.
beforeEach(() => setSiteConfig({ registration_mode: 'open' }))

afterEach(() => {
  forgetCatalogue()
  SHOW_ACTIVITY.value = false
  RECENT_TABLETS.value = []
  try {
    localStorage.clear()
  } catch {
    // no storage in this environment
  }
})
