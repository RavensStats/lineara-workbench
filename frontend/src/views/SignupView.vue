<script setup>
// Sign up. With REGISTRATION_MODE=invite it needs an invite link (/register?invite=…): the link
// is checked first, then the usual form opens with its email filled in. Without a valid link,
// the page offers to request an invite instead.
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import RequestInviteForm from '../components/RequestInviteForm.vue'
import { useAuth } from '../composables/useAuth'
import { useSiteConfig } from '../composables/useSiteConfig'

const route = useRoute()
const { registrationMode } = useSiteConfig()
const INVITE = computed(() => (typeof route.query.invite === 'string' ? route.query.invite : ''))
const inviteToken = computed(() => (registrationMode.value === 'invite' ? INVITE.value : ''))
const { username, email, password, pending, error, submit } = useAuth('register', {
  invite: inviteToken,
})

// '' (open mode), 'checking', 'valid', 'invalid' (bad or no link), 'error' (server unreachable)
const CHECK = ref('')
const ASKING = ref(false)

async function checkInvite() {
  if (registrationMode.value !== 'invite') {
    CHECK.value = ''
    return
  }
  if (!INVITE.value) {
    CHECK.value = 'invalid'
    return
  }
  CHECK.value = 'checking'
  try {
    // The token goes in the body, not the API URL, so it stays out of access logs.
    const response = await fetch('/api/invites/check', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'ASE' },
      cache: 'no-store',
      body: JSON.stringify({ token: INVITE.value }),
    })
    if (response.ok) {
      email.value = (await response.json()).email
      CHECK.value = 'valid'
    } else {
      CHECK.value = response.status === 404 ? 'invalid' : 'error'
    }
  } catch {
    CHECK.value = 'error'
  }
}

watch([registrationMode, INVITE], checkInvite, { immediate: true })
const SHOW_FORM = computed(() => registrationMode.value !== 'invite' || CHECK.value === 'valid')
</script>

<template>
  <main class="px-4 pt-20">
    <form
      v-if="SHOW_FORM"
      class="mx-auto flex max-w-sm flex-col gap-3 rounded-3xl bg-card p-6"
      :aria-busy="pending"
      @submit.prevent="submit"
    >
      <h1 class="text-center text-4xl font-black">Create an account</h1>

      <label for="signup-username" class="-mb-2 text-sm font-semibold">Username</label>
      <input
        id="signup-username"
        v-model="username"
        name="username"
        aria-label="Username"
        :disabled="pending"
        type="text"
        placeholder="Username"
        autocomplete="username"
        minlength="3"
        maxlength="64"
        pattern="[A-Za-z0-9][A-Za-z0-9._\-]{2,63}"
        aria-describedby="signup-username-hint"
        required
        class="w-full rounded-lg border border-ink/60 bg-page px-3 py-2 placeholder:text-ink/60 focus:outline-2 focus:outline-accent"
      />

      <p id="signup-username-hint" class="text-sm text-ink/80">
        3 to 64 letters, digits, dots, hyphens or underscores.
      </p>

      <label for="signup-email" class="-mb-2 text-sm font-semibold">Email</label>
      <input
        id="signup-email"
        v-model="email"
        autocomplete="email"
        name="email"
        aria-label="Email"
        :disabled="pending"
        :readonly="CHECK === 'valid'"
        :title="CHECK === 'valid' ? 'The invite is for this email address.' : undefined"
        type="email"
        placeholder="Email"
        required
        class="w-full rounded-lg border border-ink/60 bg-page px-3 py-2 placeholder:text-ink/60 read-only:text-ink/70 focus:outline-2 focus:outline-accent"
      />

      <label for="signup-password" class="-mb-2 text-sm font-semibold">Password</label>
      <input
        id="signup-password"
        v-model="password"
        name="password"
        aria-label="Password"
        :disabled="pending"
        type="password"
        placeholder="Password"
        autocomplete="new-password"
        minlength="10"
        aria-describedby="signup-password-hint"
        required
        class="w-full rounded-lg border border-ink/60 bg-page px-3 py-2 placeholder:text-ink/60 focus:outline-2 focus:outline-accent"
      />

      <p id="signup-password-hint" class="text-sm text-ink/80">At least 10 characters.</p>

      <p v-if="error" id="signup-error" role="alert">{{ error }}</p>

      <button
        :disabled="pending"
        type="submit"
        class="mx-auto cursor-pointer rounded bg-bar px-8 py-1.5 hover:brightness-75"
      >
        Sign Up
      </button>
    </form>

    <div v-else class="mx-auto flex max-w-sm flex-col gap-4">
      <section class="rounded-3xl bg-card p-6 text-center" data-testid="invite-check">
        <h1 class="text-4xl font-black">Create an account</h1>
        <p v-if="CHECK === 'checking'" role="status" class="mt-3">Checking your invite link…</p>
        <p v-else-if="CHECK === 'error'" role="alert" class="mt-3">
          Unable to check your invite link. Please try again later.
        </p>
        <template v-else>
          <p role="alert" class="mt-3" data-testid="invite-invalid">
            {{
              INVITE
                ? 'This invite link is not valid. It may have been used, revoked or expired.'
                : 'Registration is by invitation: you need an invite link to sign up.'
            }}
          </p>
          <button
            v-if="!ASKING"
            type="button"
            class="mt-4 cursor-pointer rounded bg-bar px-6 py-1.5 hover:brightness-75"
            data-testid="request-invite-open"
            @click="ASKING = true"
          >
            Request an invite
          </button>
        </template>
      </section>
      <RequestInviteForm v-if="ASKING" />
    </div>
  </main>
</template>
