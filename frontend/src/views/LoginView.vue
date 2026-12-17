<script setup>
import { onBeforeUnmount, ref } from 'vue'
import RequestInviteForm from '../components/RequestInviteForm.vue'
import { REGISTERED, useAuth } from '../composables/useAuth'
import { useSiteConfig } from '../composables/useSiteConfig'

const { username, password, pending, error, submit } = useAuth('login')
// Invite-only sign-up: instead of signing up, visitors ask for an invite.
const { registrationMode } = useSiteConfig()
const ASKING = ref(false)
// Just signed up: say the account was made (once).
const CREATED = REGISTERED.value
onBeforeUnmount(() => {
  REGISTERED.value = false
})
</script>

<template>
  <main class="px-4 pt-20">
    <form class="mx-auto flex max-w-sm flex-col gap-3 rounded-3xl bg-card p-6" :aria-busy="pending" @submit.prevent="submit">
      <h1 class="text-center text-4xl font-black">Log in</h1>

      <p v-if="CREATED" role="status" class="text-center" data-testid="registered">
        Your account was created. Log in to continue.
      </p>

      <label for="login-username" class="-mb-2 text-sm font-semibold">Username</label>
      <input
        id="login-username"
        v-model="username"
        name="username"
        aria-label="Username"
        :disabled="pending"
        type="text"
        placeholder="Username"
        autocomplete="username"
        maxlength="255"
        pattern=".*\S.*"
        required
        class="w-full rounded-lg border border-ink/60 bg-page px-3 py-2 placeholder:text-ink/60 focus:outline-2 focus:outline-accent"
      />

      <label for="login-password" class="-mb-2 text-sm font-semibold">Password</label>
      <input
        id="login-password"
        v-model="password"
        name="password"
        aria-label="Password"
        :disabled="pending"
        type="password"
        placeholder="Password"
        autocomplete="current-password"
        required
        class="w-full rounded-lg border border-ink/60 bg-page px-3 py-2 placeholder:text-ink/60 focus:outline-2 focus:outline-accent"
      />

      <p v-if="error" role="alert">{{ error }}</p>

      <button :disabled="pending" type="submit" class="mx-auto cursor-pointer rounded bg-bar px-8 py-1.5 hover:brightness-75">
        Log in
      </button>
    </form>

    <p v-if="registrationMode !== 'invite'" class="mx-auto mt-4 max-w-sm text-center">
      No account?
      <RouterLink to="/signup" class="underline" data-testid="signup-link">Sign up</RouterLink>
    </p>
    <div v-else class="mx-auto mt-4 max-w-sm">
      <p v-if="!ASKING" class="text-center">
        No account?
        <button type="button" class="cursor-pointer underline" data-testid="request-invite-open" @click="ASKING = true">
          Request an invite
        </button>
      </p>
      <RequestInviteForm v-else />
    </div>
  </main>
</template>
