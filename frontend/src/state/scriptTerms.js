// The words the core pages (home, upload, box editor, sign picker) use for this site's script,
// one entry per SCRIPT value (backend/app/scripts.py). The script comes from GET /api/config;
// until it arrives the Linear A words are shown. Pages that only make sense for Linear A (the
// SigLA corpus, the HT 13 demo, fractions) keep their own wording.
import { computed } from 'vue'
import { loadSiteConfig, SCRIPT } from '../composables/useSiteConfig'

const LINEAR_A = {
  siteName: 'Linear A Workbench',
  intro:
    'A shared workbench for reading Linear A inscriptions, the undeciphered script of Bronze Age ' +
    'Crete. A trained model suggests the signs on a tablet; scholars correct its boxes, compare ' +
    'readings and publish citable editions together.',
  object: 'tablet', // what a photo shows
  Object: 'Tablet',
  readPhoto: 'Read a tablet photo',
  // A corpus to browse (SigLA) and the HT 13 reader demo exist for Linear A only.
  corpus: true,
}

function runes(name) {
  return {
    siteName: 'Runes Workbench',
    intro:
      `A shared workbench for reading runic inscriptions in the ${name}. Scholars draw and name ` +
      'the runes on photos of stones and objects, compare readings and publish citable editions ' +
      'together.',
    object: 'inscription',
    Object: 'Inscription',
    readPhoto: 'Box the runes on a photo',
    corpus: false,
  }
}

export const SCRIPT_TERMS = {
  linear_a: LINEAR_A,
  elder_futhark: runes('Elder Futhark'),
  younger_futhark: runes('Younger Futhark'),
  medieval_runes: runes('medieval runes'),
}

/** The terms for the given script; an unknown one gets the Linear A words. */
export function termsFor(script) {
  return SCRIPT_TERMS[script] ?? LINEAR_A
}

/** This site's terms, updated when the site config arrives. */
export function useScriptTerms() {
  loadSiteConfig()
  return computed(() => termsFor(SCRIPT.value))
}
