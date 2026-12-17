<script setup>
// Ask an admin for an invite (invite-only sign-up). The server answers the same way whether or
// not this email already asked, and limits how often one address may ask.
import { ref } from 'vue'

const NAME = ref('')
const EMAIL = ref('')
const REASON = ref('')
const WEBSITE = ref('') // honeypot: people never see it, so only bots fill it in
const PENDING = ref(false)
const ERROR = ref('')
const DONE = ref('')

async function submit() {
  if (PENDING.value) return
  PENDING.value = true
  ERROR.value = ''
  try {
    const response = await fetch('/api/invites/requests', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'ASE' },
      body: JSON.stringify({
        name: NAME.value.trim(),
        email: EMAIL.value.trim(),
        reason: REASON.value.trim(),
        website: WEBSITE.value,
      }),
    })
    const body = await response.json().catch(() => null)
    if (response.ok) {
      DONE.value = body?.message || 'Request received.'
      return
    }
    if (response.status === 429) {
      ERROR.value =
        typeof body?.detail === 'string' ? body.detail : 'Too many requests. Try again later.'
    } else if (response.status === 422) {
      ERROR.value = 'Please check your details.'
    } else {
      ERROR.value = 'The service is unavailable. Please try again later.'
    }
  } catch {
    ERROR.value = 'Unable to reach the server. Check your connection and try again.'
  } finally {
    PENDING.value = false
  }
}
</script>

<template>
  <section
    class="rounded-3xl bg-card p-6"
    aria-labelledby="request-invite-h"
    data-testid="request-invite"
  >
    <h2 id="request-invite-h" class="text-center text-2xl font-black uppercase">
      Request an invite
    </h2>
    <p
      v-if="DONE"
      role="status"
      aria-live="polite"
      class="mt-3 text-center"
      data-testid="request-invite-done"
    >
      {{ DONE }}
    </p>
    <form
      v-else
      class="mt-3 flex flex-col gap-3"
      :aria-busy="PENDING"
      data-testid="request-invite-form"
      @submit.prevent="submit"
    >
      <p class="text-sm text-ink/80">
        Registration is by invitation. Tell us who you are and an admin will send you a link.
      </p>
      <label class="flex flex-col gap-1 text-sm font-semibold" for="request-invite-name">
        Name
        <input
          id="request-invite-name"
          v-model="NAME"
          name="name"
          :disabled="PENDING"
          type="text"
          autocomplete="name"
          maxlength="100"
          pattern=".*\S.*"
          required
          :aria-invalid="ERROR ? 'true' : undefined"
          :aria-describedby="ERROR ? 'request-invite-error' : undefined"
          class="w-full rounded-lg bg-page px-3 py-2 font-normal placeholder:text-ink/40 focus:outline-2 focus:outline-accent"
        />
      </label>
      <label class="flex flex-col gap-1 text-sm font-semibold" for="request-invite-email">
        Email
        <input
          id="request-invite-email"
          v-model="EMAIL"
          name="email"
          :disabled="PENDING"
          type="email"
          autocomplete="email"
          maxlength="255"
          required
          :aria-invalid="ERROR ? 'true' : undefined"
          :aria-describedby="ERROR ? 'request-invite-error' : undefined"
          class="w-full rounded-lg bg-page px-3 py-2 font-normal placeholder:text-ink/40 focus:outline-2 focus:outline-accent"
        />
      </label>
      <label class="flex flex-col gap-1 text-sm font-semibold" for="request-invite-reason">
        Why would you like an account? (optional)
        <textarea
          id="request-invite-reason"
          v-model="REASON"
          name="reason"
          :disabled="PENDING"
          maxlength="1000"
          rows="3"
          aria-describedby="request-invite-reason-hint"
          class="w-full rounded-lg bg-page px-3 py-2 font-normal placeholder:text-ink/40 focus:outline-2 focus:outline-accent"
        />
        <span id="request-invite-reason-hint" class="font-normal text-ink/80"
          >Up to 1000 characters; links are removed.</span
        >
      </label>
      <!-- Honeypot: hidden from people and screen readers; a bot that fills it in is ignored. -->
      <div class="absolute -left-[9999px] h-px w-px overflow-hidden" aria-hidden="true">
        <label>
          Website
          <input
            v-model="WEBSITE"
            name="website"
            type="text"
            tabindex="-1"
            autocomplete="off"
            data-testid="request-invite-website"
          />
        </label>
      </div>
      <p
        v-if="ERROR"
        id="request-invite-error"
        role="alert"
        class="text-confidence-low"
        data-testid="request-invite-error"
      >
        {{ ERROR }}
      </p>
      <button
        :disabled="PENDING"
        type="submit"
        class="mx-auto cursor-pointer rounded bg-bar px-8 py-1.5 hover:brightness-75"
      >
        Send request
      </button>
    </form>
  </section>
</template>
