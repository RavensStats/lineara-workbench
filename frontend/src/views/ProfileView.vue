<script setup>
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import ChangePasswordForm from '../components/ChangePasswordForm.vue'
import { forgetSession, loadSession, logoutSession, sessionFetch } from '../state/session'

const router = useRouter()
const userId = ref(null)
const profile = ref(null)
const loading = ref(false)
const error = ref('')
const user = computed(() => ({
  name: profile.value?.username ?? 'Profile',
  avatar: '',
  details: [
    { label: 'Username', value: profile.value?.username ?? '—' },
    { label: 'Email', value: profile.value?.email ?? '—' },
    { label: 'Symbols clustered', value: '—' },
  ],
}))

async function loadProfile() {
  if (loading.value) return
  loading.value = true
  error.value = ''
  profile.value = null
  try {
    profile.value = await loadSession()
    userId.value = profile.value.id
  } catch (failure) {
    error.value = failure.status === 401 ? failure.message : 'Your profile could not be loaded. Please try again.'
    userId.value = null
  } finally {
    loading.value = false
  }
}

async function logout() {
  try {
    await logoutSession()
  } catch {
    error.value = 'Unable to log out. Please try again.'
    return
  }
  profile.value = null
  await router.push('/login')
}

// Deleting the account (docs/privacy.md): the password again, and an explicit confirmation.
const deleting = ref(false)
const deletePassword = ref('')
const deleteConfirmed = ref(false)
const deletePending = ref(false)
const deleteError = ref('')

async function deleteAccount() {
  if (deletePending.value || !deletePassword.value || !deleteConfirmed.value) return
  deletePending.value = true
  deleteError.value = ''
  try {
    const response = await sessionFetch('/api/users/me', {
      method: 'DELETE',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: deletePassword.value }),
    })
    if (!response.ok) {
      const body = await response.json().catch(() => null)
      deleteError.value =
        typeof body?.detail === 'string' ? body.detail : 'Your account could not be deleted.'
      return
    }
    forgetSession()
    profile.value = null
    await router.push({ path: '/', query: { account: 'deleted' } })
  } catch (failure) {
    deleteError.value = failure.message || 'Your account could not be deleted.'
  } finally {
    deletePassword.value = ''
    deletePending.value = false
  }
}

onMounted(loadProfile)
</script>

<template>
  <main class="px-4 pt-10 pb-10">
    <nav aria-label="Profile" class="mx-auto mb-8 flex max-w-4xl gap-4">
      <RouterLink
        to="/profile"
        class="relative rounded px-4 py-2 text-center hover:bg-bar focus-visible:outline-2"
        active-class="bg-bar font-bold"
        exact-active-class="bg-bar font-bold"
      >
        <span class="invisible font-bold" aria-hidden="true">Profile</span>
        <span class="absolute inset-0 flex items-center justify-center">
          Profile
        </span>
      </RouterLink>

      <RouterLink
        to="/profile/history"
        class="relative rounded px-4 py-2 text-center hover:bg-bar focus-visible:outline-2"
        active-class="bg-bar font-bold"
      >
        <span class="invisible font-bold" aria-hidden="true">History</span>
        <span class="absolute inset-0 flex items-center justify-center">
          History
        </span>
      </RouterLink>
    </nav>
    <section class="mx-auto flex max-w-4xl flex-col items-center gap-8 rounded-3xl bg-card p-8 sm:flex-row sm:items-start sm:gap-12 sm:p-10">
   
      <div class="h-48 w-48 shrink-0 overflow-hidden rounded-full ring-4 ring-bar">
        <img
          v-if="user.avatar"
          :src="user.avatar"
          alt=""
          class="h-full w-full object-cover"
        />
        <span v-else class="block h-full w-full bg-bar" />
      </div>

      <div class="w-full min-w-0 text-center sm:text-left">
        <h1 class="text-3xl font-bold">{{ user.name }}</h1>

        <p v-if="loading" role="status">Loading your profile…</p>
        <p v-if="error" role="alert">{{ error }}</p>
        <template v-if="!userId && !loading">
          <p v-if="!error">Log in to view your profile.</p>
          <RouterLink to="/login">Log in</RouterLink>
        </template>
        <button v-if="error" type="button" @click="loadProfile">Try again</button>

        <dl v-if="profile" class="mt-6 divide-y divide-ink/10 text-left">
          <div
            v-for="item in user.details"
            :key="item.label"
            class="flex justify-between gap-4 py-2"
          >
            <dt class="text-ink/80">{{ item.label }}</dt>
            <dd class="font-medium">{{ item.value }}</dd>
          </div>
        </dl>

        <div v-if="profile" class="mt-8 flex justify-center gap-3 sm:justify-start">
          <button
            type="button"
            class="mx-auto cursor-pointer rounded bg-bar px-8 py-1.5 hover:brightness-75"
            @click="logout"
          >
            Log out
          </button>
        </div>

        <ChangePasswordForm v-if="profile" />
      </div>
    </section>
    <section
      v-if="profile"
      class="mx-auto mt-8 max-w-4xl rounded-3xl bg-card p-8"
      aria-labelledby="delete-account-title"
    >
      <h2 id="delete-account-title" class="text-xl font-bold">Delete your account</h2>
      <p class="mt-2 text-sm">
        Your uploads, private notes and copies, notifications, bookmarks and votes are deleted, and
        you are logged out everywhere. What you published (discussion and glyph comments, edits to
        shared copies, released editions) stays, credited to “former member” instead of your name.
        This cannot be undone.
      </p>
      <button
        v-if="!deleting"
        type="button"
        class="mt-4 cursor-pointer rounded border border-worse px-4 py-1.5 text-worse"
        @click="deleting = true"
      >
        Delete my account…
      </button>
      <form v-else class="mt-4 space-y-3" @submit.prevent="deleteAccount">
        <label class="block text-sm font-semibold">
          Your password
          <input
            v-model="deletePassword"
            type="password"
            autocomplete="current-password"
            required
            :disabled="deletePending"
            class="mt-1 block w-full max-w-sm rounded border border-ink/30 bg-white px-3 py-2 font-normal"
          />
        </label>
        <label class="flex items-start gap-2 text-sm">
          <input v-model="deleteConfirmed" type="checkbox" :disabled="deletePending" class="mt-1" />
          <span>I understand that my account and private data will be deleted for good.</span>
        </label>
        <div class="flex gap-4">
          <button
            type="submit"
            :disabled="deletePending || !deletePassword || !deleteConfirmed"
            class="cursor-pointer rounded bg-worse px-4 py-1.5 text-white disabled:opacity-50"
          >
            {{ deletePending ? 'Deleting…' : 'Delete my account' }}
          </button>
          <button type="button" class="underline" @click="deleting = false">Cancel</button>
        </div>
        <p v-if="deleteError" role="alert" class="text-sm text-worse">{{ deleteError }}</p>
      </form>
    </section>
  </main>
</template>
