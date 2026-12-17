<script setup>
// Set a new password with a one-time link an admin made (/reset-password?token=…). The link is
// checked first; the token travels in request bodies, not in API URLs.
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

const route = useRoute()
const TOKEN = computed(() => (typeof route.query.token === 'string' ? route.query.token : ''))
// 'checking', 'valid', 'invalid', 'error', 'done'
const STATE = ref('checking')
const USERNAME = ref('')
const NEW = ref('')
const REPEAT = ref('')
const BUSY = ref(false)
const ERROR = ref('')
const HEADERS = { 'Content-Type': 'application/json', 'X-Requested-With': 'ASE' }

async function check() {
  if (!TOKEN.value) {
    STATE.value = 'invalid'
    return
  }
  try {
    const response = await fetch('/api/users/password-reset/check', {
      method: 'POST',
      headers: HEADERS,
      cache: 'no-store',
      body: JSON.stringify({ token: TOKEN.value }),
    })
    if (response.ok) {
      USERNAME.value = (await response.json()).username
      STATE.value = 'valid'
    } else {
      STATE.value = response.status === 404 ? 'invalid' : 'error'
    }
  } catch {
    STATE.value = 'error'
  }
}

async function reset() {
  ERROR.value = ''
  if (NEW.value !== REPEAT.value) {
    ERROR.value = 'The new passwords do not match.'
    return
  }
  BUSY.value = true
  try {
    const response = await fetch('/api/users/password-reset', {
      method: 'POST',
      headers: HEADERS,
      body: JSON.stringify({ token: TOKEN.value, new_password: NEW.value }),
    })
    if (response.ok) STATE.value = 'done'
    else if (response.status === 404) STATE.value = 'invalid'
    else
      ERROR.value =
        {
          422: 'The new password needs at least 10 characters.',
          429: 'Too many attempts. Please try again later.',
        }[response.status] || 'Your password could not be set. Please try again later.'
  } catch {
    ERROR.value = "Couldn't reach the server. Check your connection and try again."
  } finally {
    NEW.value = REPEAT.value = ''
    BUSY.value = false
  }
}

onMounted(check)
</script>

<template>
  <main class="px-4 pt-20">
    <section class="mx-auto flex max-w-sm flex-col gap-3 rounded-3xl bg-card p-6">
      <h1 class="text-center text-3xl font-black">Set a new password</h1>
      <p v-if="STATE === 'checking'" role="status">Checking your link…</p>
      <p v-else-if="STATE === 'error'" role="alert">
        Unable to check your link. Please try again later.
      </p>
      <p v-else-if="STATE === 'invalid'" role="alert" data-testid="reset-invalid">
        This password reset link is not valid. It may have been used or expired. Ask an admin for a
        new one.
      </p>
      <template v-else-if="STATE === 'done'">
        <p role="status" data-testid="reset-done">
          Your password has been set. Log in with your new password.
        </p>
        <RouterLink to="/login" class="mx-auto rounded bg-bar px-8 py-1.5">Log in</RouterLink>
      </template>
      <form
        v-else
        class="flex flex-col gap-3"
        :aria-busy="BUSY"
        data-testid="reset-form"
        @submit.prevent="reset"
      >
        <p>
          For the account <strong data-testid="reset-username">{{ USERNAME }}</strong
          >. Setting it logs this account out everywhere.
        </p>
        <label class="flex flex-col gap-1 text-sm font-semibold">
          New password
          <input
            v-model="NEW"
            type="password"
            autocomplete="new-password"
            minlength="10"
            required
            aria-describedby="reset-hint"
            :disabled="BUSY"
            class="rounded-lg bg-page px-3 py-2 font-normal"
            data-testid="reset-new"
          />
        </label>
        <p id="reset-hint" class="text-sm text-ink/80">At least 10 characters.</p>
        <label class="flex flex-col gap-1 text-sm font-semibold">
          New password again
          <input
            v-model="REPEAT"
            type="password"
            autocomplete="new-password"
            minlength="10"
            required
            :disabled="BUSY"
            class="rounded-lg bg-page px-3 py-2 font-normal"
            data-testid="reset-repeat"
          />
        </label>
        <p v-if="ERROR" role="alert" data-testid="reset-error">{{ ERROR }}</p>
        <button
          type="submit"
          :disabled="BUSY"
          class="mx-auto cursor-pointer rounded bg-bar px-8 py-1.5 hover:brightness-75 disabled:opacity-60"
        >
          Set password
        </button>
      </form>
    </section>
  </main>
</template>
