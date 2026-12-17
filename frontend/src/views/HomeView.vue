<script setup>
// The landing page: what the site is, what anyone can do without an account, and how to join.
import WelcomeTour from '../components/WelcomeTour.vue'
import { sessionUser } from '../state/session'
import { useScriptTerms } from '../state/scriptTerms'

const TERMS = useScriptTerms() // Linear A or a rune script (SCRIPT)

const primary =
  'rounded bg-bar px-6 py-2 font-medium shadow-sm hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink'
const secondary =
  'rounded border border-ink/40 px-6 py-2 font-medium hover:bg-card focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink'
</script>

<template>
  <main class="mx-auto flex max-w-3xl flex-col items-center gap-12 px-6 py-16 text-center">
    <section class="flex flex-col items-center gap-6">
      <h1 class="text-4xl font-light sm:text-6xl" data-testid="site-name">{{ TERMS.siteName }}</h1>
      <p class="max-w-2xl text-base leading-relaxed sm:text-lg" data-testid="site-intro">
        {{ TERMS.intro }}
      </p>
      <nav aria-label="Start here" class="flex flex-wrap justify-center gap-3">
        <RouterLink v-if="TERMS.corpus" to="/tablets" :class="primary">Browse tablets</RouterLink>
        <RouterLink to="/signs" :class="secondary">Find a sign</RouterLink>
        <RouterLink to="/tutorials" :class="secondary">Watch the tour</RouterLink>
      </nav>
    </section>

    <WelcomeTour />

    <section class="flex flex-col items-center gap-3" aria-labelledby="without-account">
      <h2 id="without-account" class="text-xl font-bold">No account needed to look around</h2>
      <p v-if="TERMS.corpus" class="max-w-2xl leading-relaxed">
        Anyone can browse the corpus of tablets and signs, try the reader on the HT 13 demo tablet,
        read released editions and download them as CSV, JSON, TEI or images.
      </p>
      <p v-else class="max-w-2xl leading-relaxed">
        Anyone can read released editions and download them as CSV, JSON, TEI or images.
      </p>
    </section>

    <section class="flex flex-col items-center gap-3" aria-labelledby="join">
      <h2 id="join" class="text-xl font-bold">Contributing</h2>
      <p class="max-w-2xl leading-relaxed">
        Uploading photos, correcting readings, discussing signs and building editions need an
        account. Accounts are by invitation, so that the editions stay scholarly.
      </p>
      <div v-if="!sessionUser" class="flex flex-wrap justify-center gap-3">
        <RouterLink to="/signup" :class="primary" data-testid="home-request-invite"
          >Request an invite</RouterLink
        >
        <RouterLink to="/login" :class="secondary">Log in</RouterLink>
      </div>
      <RouterLink v-else to="/analysis" :class="primary">{{ TERMS.readPhoto }}</RouterLink>
      <p class="text-sm text-ink/80">
        Please read the
        <RouterLink to="/guidelines" class="underline">community guidelines</RouterLink>
        and how we handle your data in the
        <RouterLink to="/privacy" class="underline">privacy notice</RouterLink>.
      </p>
    </section>
  </main>
</template>
