<script setup>
// Shown on every page: the source of the running version (AGPL-3.0), the SigLA credit for the
// drawings and transcriptions the site shows, and the privacy, guidelines and contact links.
import { contactEmail, sourceLink } from '../state/siteInfo'

const SOURCE = sourceLink()
const CONTACT = contactEmail()
const linkClass =
  'underline hover:no-underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink'
</script>

<template>
  <footer class="mt-16 border-t border-ink/20 px-6 py-6 text-sm" data-testid="site-footer">
    <div class="mx-auto flex max-w-6xl flex-col gap-3">
      <nav aria-label="Site information" class="flex flex-wrap gap-x-6 gap-y-2">
        <RouterLink to="/privacy" :class="linkClass">Privacy</RouterLink>
        <RouterLink to="/guidelines" :class="linkClass">Community guidelines</RouterLink>
        <a
          v-if="CONTACT"
          :href="`mailto:${CONTACT}`"
          :class="linkClass"
          data-testid="footer-contact"
          >Contact</a
        >
        <a :href="SOURCE.href" :class="linkClass" rel="noopener" data-testid="footer-source">
          Source code<template v-if="SOURCE.commit"> ({{ SOURCE.commit }})</template>
        </a>
      </nav>
      <p class="text-ink/80" data-testid="footer-sigla">
        Linear A drawings and transcriptions are adapted from
        <a href="https://sigla.phis.me/" :class="linkClass" rel="noopener">SigLA</a>
        (E. Salgarella and S. Castellan) via
        <a href="https://lineara.eu/" :class="linkClass" rel="noopener">lineara.eu</a>, licensed
        <a
          href="https://creativecommons.org/licenses/by-nc-sa/4.0/"
          :class="linkClass"
          rel="license noopener"
          >CC BY-NC-SA 4.0</a
        >. The site's code is MIT licensed; as deployed with Ultralytics it is offered under
        AGPL-3.0 through the source link above.
      </p>
    </div>
  </footer>
</template>
