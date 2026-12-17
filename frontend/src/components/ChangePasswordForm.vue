<script setup>
// Change your password: needs the current one. The server ends your other sessions and gives
// this one a new session, so the page keeps working with the new CSRF token it returns.
import { ref } from 'vue'
import { acceptSession, sessionFetch } from '../state/session'

const CURRENT = ref('')
const NEW = ref('')
const REPEAT = ref('')
const BUSY = ref(false)
const ERROR = ref('')
const DONE = ref(false)

async function change() {
  ERROR.value = ''
  DONE.value = false
  if (NEW.value !== REPEAT.value) {
    ERROR.value = 'The new passwords do not match.'
    return
  }
  BUSY.value = true
  try {
    const response = await sessionFetch('/api/users/me/password', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ current_password: CURRENT.value, new_password: NEW.value }),
    })
    if (!response.ok) {
      ERROR.value =
        {
          401: 'Your session has expired. Please log in again.',
          403: 'Your current password is not correct.',
          422: 'The new password needs at least 10 characters.',
          429: 'Too many attempts. Please try again later.',
        }[response.status] || 'Your password could not be changed. Please try again later.'
      return
    }
    acceptSession(await response.json())
    DONE.value = true
  } catch (error) {
    ERROR.value =
      error instanceof TypeError
        ? "Couldn't reach the server. Check your connection and try again."
        : error.message
  } finally {
    CURRENT.value = NEW.value = REPEAT.value = ''
    BUSY.value = false
  }
}
</script>

<template>
  <form
    class="mt-8 flex max-w-sm flex-col gap-3 text-left"
    aria-labelledby="password-h"
    :aria-busy="BUSY"
    data-testid="change-password"
    @submit.prevent="change"
  >
    <h2 id="password-h" class="text-xl font-bold">Change password</h2>
    <label class="flex flex-col gap-1 text-sm font-semibold">
      Current password
      <input
        v-model="CURRENT"
        type="password"
        autocomplete="current-password"
        required
        :disabled="BUSY"
        class="rounded-lg bg-page px-3 py-2 font-normal"
        data-testid="password-current"
      />
    </label>
    <label class="flex flex-col gap-1 text-sm font-semibold">
      New password
      <input
        v-model="NEW"
        type="password"
        autocomplete="new-password"
        minlength="10"
        required
        aria-describedby="password-new-hint"
        :disabled="BUSY"
        class="rounded-lg bg-page px-3 py-2 font-normal"
        data-testid="password-new"
      />
    </label>
    <p id="password-new-hint" class="text-sm text-ink/80">
      At least 10 characters. You stay logged in here; other devices are logged out.
    </p>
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
        data-testid="password-repeat"
      />
    </label>
    <p v-if="ERROR" role="alert" data-testid="password-error">{{ ERROR }}</p>
    <p v-if="DONE" role="status" data-testid="password-done">Your password has been changed.</p>
    <button
      type="submit"
      :disabled="BUSY"
      class="cursor-pointer self-start rounded bg-bar px-6 py-1.5 hover:brightness-75 disabled:opacity-60"
    >
      Change password
    </button>
  </form>
</template>
