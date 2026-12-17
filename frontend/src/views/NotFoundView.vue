<script setup>
// Any URL no route matches: say so, rather than an empty page under the top bar.
import { useRoute } from 'vue-router'

const route = useRoute()
const linkClass =
  'rounded bg-bar px-4 py-2 font-medium hover:brightness-95 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ink'
</script>

<template>
  <main class="mx-auto flex max-w-2xl flex-col items-center gap-6 px-6 py-16 text-center">
    <h1 class="text-3xl font-bold">Page not found</h1>
    <p class="leading-relaxed">
      There is no page at <code class="break-all">{{ route.fullPath }}</code
      >. The link may be mistyped, or the page may have moved.
    </p>
    <nav aria-label="Places to go instead" class="flex flex-wrap justify-center gap-3">
      <RouterLink to="/" :class="linkClass">Home</RouterLink>
      <RouterLink to="/tablets" :class="linkClass">Tablets</RouterLink>
      <RouterLink to="/signs" :class="linkClass">Signs</RouterLink>
    </nav>
  </main>
</template>
