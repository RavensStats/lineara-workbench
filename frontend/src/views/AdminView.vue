<script setup>
// Admins find users and grant or remove the admin and reviewer roles (#80).
// The server checks the role on every request; this page only hides what it would refuse.
import InvitesPanel from '../components/admin/InvitesPanel.vue'
import VotingRightsEditor from '../components/admin/VotingRightsEditor.vue'
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useSiteConfig } from '../composables/useSiteConfig'
import { loadSession, sessionFetch, sessionUser } from '../state/session'

const PAGE_SIZE = 50
const ROLES = [
  { key: 'admin', label: 'Admin' },
  { key: 'reviewer', label: 'Reviewer' },
]

const router = useRouter()
const { registrationMode } = useSiteConfig() // the Invites panel is for invite-only sign-up
const QUERY = ref('')
const USERS = ref([])
const TOTAL = ref(0)
const OFFSET = ref(0)
const LOADING = ref(false)
const ERROR = ref('')
const FORBIDDEN = ref(false)
const NOTICE = ref('')
const SAVING = ref(null)
const RESET = ref(null) // { username, link, expires } of the reset link made last (shown once)
const COPIED = ref(false)
let searched = ''

const PAGES = computed(() => ({
  from: TOTAL.value ? OFFSET.value + 1 : 0,
  to: OFFSET.value + USERS.value.length,
  previous: OFFSET.value > 0,
  next: OFFSET.value + PAGE_SIZE < TOTAL.value,
}))

const isSelf = (user) => user.id === sessionUser.value?.id
const failure = (error) =>
  error instanceof TypeError
    ? "Couldn't reach the server. Check your connection and try again."
    : error.message

async function detail(response, fallback) {
  const body = await response.json().catch(() => null)
  return typeof body?.detail === 'string' ? body.detail : fallback
}

let loadId = 0
async function load(offset = 0) {
  const mine = ++loadId
  LOADING.value = true
  ERROR.value = ''
  try {
    const query = new URLSearchParams({ q: searched, limit: PAGE_SIZE, offset })
    const response = await sessionFetch(`/api/admin/users?${query}`)
    if (mine !== loadId) return
    if (response.status === 401) {
      await router.push({ path: '/login', query: { redirect: '/admin' } })
      return
    }
    if (response.status === 403) {
      FORBIDDEN.value = true
      return
    }
    if (!response.ok) throw new Error('The users could not be loaded. Please try again.')
    const page = await response.json()
    USERS.value = page.items
    TOTAL.value = page.total
    OFFSET.value = offset
  } catch (error) {
    ERROR.value = failure(error)
  } finally {
    LOADING.value = false
  }
}

function search() {
  searched = QUERY.value.trim()
  NOTICE.value = ''
  load(0)
}

// Explains why a box can't be changed, or null when it can.
function lockReason(user, role) {
  if (user.state === 'deleted') return 'Deleted account.'
  if (user.state === 'suspended') return 'Suspended: lift the suspension first.'
  if (role === 'admin' && isSelf(user) && user.admin)
    return 'You cannot remove your own admin role.'
  if (role === 'reviewer' && user.reviewer_from_env)
    return 'Always a reviewer (set in the server settings).'
  return null
}

async function toggle(user, role, event) {
  const grant = !user[role]
  SAVING.value = `${user.id}-${role}`
  NOTICE.value = ''
  ERROR.value = ''
  try {
    const response = await sessionFetch(`/api/admin/users/${user.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ [role]: grant }),
    })
    if (!response.ok)
      throw new Error(await detail(response, 'The role could not be changed. Please try again.'))
    const updated = await response.json()
    USERS.value = USERS.value.map((row) => (row.id === updated.id ? updated : row))
    NOTICE.value = `${updated.username} is ${grant ? 'now' : 'no longer'} ${role === 'admin' ? 'an admin' : 'a reviewer'}.`
  } catch (error) {
    ERROR.value = failure(error)
    // The box flipped when clicked; put it back, since the role did not change.
    if (event?.target) event.target.checked = user[role]
  } finally {
    SAVING.value = null
  }
}

// A one-time link for a user to set a new password (24 hours). It is shown only now.
async function resetLink(user) {
  ERROR.value = ''
  NOTICE.value = ''
  RESET.value = null
  SAVING.value = `${user.id}-reset`
  try {
    const response = await sessionFetch(`/api/admin/users/${user.id}/password-reset`, {
      method: 'POST',
    })
    if (!response.ok)
      throw new Error(await detail(response, 'The reset link could not be made. Please try again.'))
    const made = await response.json()
    const link = made.link.startsWith('/') ? `${window.location.origin}${made.link}` : made.link
    RESET.value = { username: user.username, link, expires: made.expires_at }
    COPIED.value = false
  } catch (error) {
    ERROR.value = failure(error)
  } finally {
    SAVING.value = null
  }
}

async function copyReset() {
  try {
    await navigator.clipboard.writeText(RESET.value.link)
    COPIED.value = true
  } catch {
    ERROR.value = 'Copying failed: select the link and copy it.'
  }
}

// Training export (#87): every corrected copy, plus approved label corrections.
const EXPORTING = ref('')
// Anyone can register and correct boxes: by default the export takes admins' and reviewers' copies only (#98).
const EVERYONE = ref(false)
// Or each tablet's accepted edition release only: one agreed version per tablet (workbench).
const ACCEPTED_ONLY = ref(false)
const VOTING = ref(null) // the user whose voting rights are open

// Account states: an admin suspends an account, or lifts its suspension, with a reason that is
// kept in the moderation log. Deleted and suspended accounts get no roles, voting rights or
// reset links (the server refuses them with 409); deletion is final.
const MIN_REASON = 15
const STATE = ref(null) // { user, suspend } while the reason form is open
const STATE_REASON = ref('')
const STATE_REASON_OK = computed(
  () => STATE_REASON.value.trim().split(/\s+/).join(' ').length >= MIN_REASON,
)
const isActive = (user) => (user.state ?? 'active') === 'active'

function openState(user) {
  STATE.value = { user, suspend: isActive(user) }
  STATE_REASON.value = ''
  NOTICE.value = ''
  ERROR.value = ''
}

async function changeState() {
  const { user, suspend } = STATE.value
  SAVING.value = `${user.id}-state`
  ERROR.value = ''
  try {
    const response = await sessionFetch(
      `/api/admin/users/${user.id}/${suspend ? 'suspend' : 'unsuspend'}`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: STATE_REASON.value }),
      },
    )
    if (!response.ok)
      throw new Error(await detail(response, 'The change could not be saved. Please try again.'))
    const updated = await response.json()
    USERS.value = USERS.value.map((row) => (row.id === updated.id ? updated : row))
    if (VOTING.value?.id === updated.id) VOTING.value = null
    NOTICE.value = suspend
      ? `${updated.username} is suspended and was logged out everywhere.`
      : `${updated.username} can log in again.`
    STATE.value = null
  } catch (error) {
    ERROR.value = failure(error)
  } finally {
    SAVING.value = null
  }
}

async function download(kind) {
  EXPORTING.value = kind
  ERROR.value = ''
  try {
    const suffix = ACCEPTED_ONLY.value
      ? '?accepted_only=true'
      : EVERYONE.value
        ? '?everyone=true'
        : ''
    const response = await sessionFetch(
      `${kind === 'zip' ? '/api/admin/export/corrections.zip' : '/api/admin/export/corrections'}${suffix}`,
    )
    if (!response.ok)
      throw new Error(await detail(response, 'The export failed. Please try again.'))
    const blob =
      kind === 'zip'
        ? await response.blob()
        : new Blob([JSON.stringify(await response.json(), null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = kind === 'zip' ? 'corrections-yolo.zip' : 'corrections.json'
    link.click()
    URL.revokeObjectURL(url)
  } catch (error) {
    ERROR.value = failure(error)
  } finally {
    EXPORTING.value = ''
  }
}

onMounted(async () => {
  // The router guard usually loaded the session already; the page needs it to mark your own row.
  if (!sessionUser.value) await loadSession().catch(() => {})
  load(0)
})
</script>

<template>
  <main class="mx-auto max-w-4xl px-6 py-10">
    <h1 class="text-3xl font-bold">Admin</h1>

    <p v-if="FORBIDDEN" role="alert" class="mt-6 rounded-2xl bg-card p-6">
      Only admins can see this page.
    </p>

    <template v-else>
      <p class="mt-2 text-ink/80">
        Admins manage roles. Reviewers approve or reject sign corrections before they become
        training labels.
      </p>

      <section class="mt-6 rounded-2xl bg-card p-5" aria-labelledby="export-h">
        <h2 id="export-h" class="text-xl font-bold">Training data</h2>
        <p class="mt-1 text-sm text-ink/80">
          Corrected boxes, with approved sign corrections, to train the reader on. JSON matches the
          format of the training set; the YOLO zip has images, labels and the class list.
        </p>
        <label class="mt-3 flex items-center gap-2 text-sm">
          <input v-model="EVERYONE" type="checkbox" data-testid="export-everyone" />
          Include copies by all users, not only admins and reviewers (not reviewed)
        </label>
        <label class="mt-2 flex items-center gap-2 text-sm">
          <input v-model="ACCEPTED_ONLY" type="checkbox" data-testid="export-accepted" />
          Only each tablet's accepted edition (one agreed version per tablet, instead of every copy)
        </label>
        <div class="mt-3 flex flex-wrap gap-3">
          <button
            type="button"
            class="cursor-pointer rounded border border-ink/30 px-4 py-2 hover:bg-ink/5 disabled:opacity-60"
            :disabled="EXPORTING !== ''"
            data-testid="export-json"
            @click="download('json')"
          >
            {{ EXPORTING === 'json' ? 'Exporting…' : 'Export corrections (JSON)' }}
          </button>
          <button
            type="button"
            class="cursor-pointer rounded border border-ink/30 px-4 py-2 hover:bg-ink/5 disabled:opacity-60"
            :disabled="EXPORTING !== ''"
            data-testid="export-zip"
            @click="download('zip')"
          >
            {{ EXPORTING === 'zip' ? 'Exporting…' : 'Export as YOLO dataset (zip)' }}
          </button>
        </div>
      </section>

      <InvitesPanel v-if="registrationMode === 'invite'" />

      <form class="mt-6 flex flex-wrap items-end gap-3" role="search" @submit.prevent="search">
        <label class="flex flex-col gap-1 text-sm font-semibold" for="user-search">
          Find a user
          <input
            id="user-search"
            v-model="QUERY"
            type="search"
            maxlength="255"
            placeholder="Username or email"
            class="w-72 rounded border border-ink/30 bg-white px-3 py-2 font-normal"
          />
        </label>
        <button
          type="submit"
          class="cursor-pointer rounded bg-bar px-4 py-2 font-semibold hover:brightness-95"
        >
          Search
        </button>
      </form>

      <p v-if="NOTICE" role="status" class="mt-6 rounded-lg bg-accent/10 p-3">{{ NOTICE }}</p>
      <section
        v-if="RESET"
        class="mt-6 rounded-lg bg-accent/10 p-3"
        aria-labelledby="reset-h"
        data-testid="reset-link"
      >
        <h2 id="reset-h" class="font-semibold">Password reset link for {{ RESET.username }}</h2>
        <p class="text-sm">
          It works once, for 24 hours, and is shown only now. Give it to {{ RESET.username }} over a
          channel you trust; using it logs the account out everywhere.
        </p>
        <div class="mt-2 flex flex-wrap gap-2">
          <label class="sr-only" for="reset-url">Reset link</label>
          <input
            id="reset-url"
            :value="RESET.link"
            readonly
            class="min-w-0 flex-1 rounded border border-ink/30 bg-white px-2 py-1 text-sm"
            data-testid="reset-link-url"
          />
          <button
            type="button"
            class="cursor-pointer rounded bg-bar px-3 py-1"
            data-testid="reset-copy"
            @click="copyReset"
          >
            {{ COPIED ? 'Copied' : 'Copy' }}
          </button>
        </div>
      </section>
      <p v-if="ERROR" role="alert" class="mt-6 text-worse">{{ ERROR }}</p>
      <p v-if="LOADING" role="status" class="mt-6">Loading users…</p>
      <p v-else-if="!ERROR && !USERS.length" class="mt-8 rounded-2xl bg-card p-6">
        No users found.
      </p>

      <div v-if="USERS.length" class="mt-6 overflow-x-auto">
        <table class="w-full border-collapse text-left" data-testid="admin-users">
          <caption class="sr-only">
            Users and their roles
          </caption>
          <thead>
            <tr class="border-b border-ink/20">
              <th scope="col" class="py-2 pr-4">User</th>
              <th v-for="role in ROLES" :key="role.key" scope="col" class="py-2 pr-4 text-center">
                {{ role.label }}
              </th>
              <th scope="col" class="py-2 pr-4 text-center">Voting</th>
              <th scope="col" class="py-2 pr-4 text-center">Password</th>
              <th scope="col" class="py-2 pr-4 text-center">Account</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="user in USERS"
              :key="user.id"
              class="border-b border-ink/10"
              :class="{ 'text-ink/60': !isActive(user) }"
              data-testid="admin-user"
            >
              <th scope="row" class="py-2 pr-4 font-normal">
                <span class="font-semibold">{{ user.username }}</span>
                <span v-if="isSelf(user)" class="text-ink/80"> (you)</span>
                <span
                  v-if="!isActive(user)"
                  class="ml-1 rounded bg-ink/10 px-1.5 text-xs font-semibold uppercase"
                  data-testid="account-state"
                  >{{ user.state }}</span
                >
                <span class="block text-sm text-ink/80">{{ user.email }}</span>
                <span
                  v-if="user.state === 'suspended' && user.suspended_reason"
                  class="block text-xs text-ink/80"
                  >Suspended: “{{ user.suspended_reason }}”</span
                >
              </th>
              <td v-for="role in ROLES" :key="role.key" class="py-2 pr-4 text-center">
                <input
                  type="checkbox"
                  class="h-5 w-5 cursor-pointer accent-accent disabled:cursor-not-allowed"
                  :checked="user[role.key] || (role.key === 'reviewer' && user.reviewer_from_env)"
                  :disabled="SAVING !== null || lockReason(user, role.key) !== null"
                  :title="lockReason(user, role.key) ?? undefined"
                  :aria-label="`${role.label}: ${user.username}`"
                  :data-testid="`role-${role.key}`"
                  @change="toggle(user, role.key, $event)"
                />
                <span v-if="lockReason(user, role.key)" class="block text-xs text-ink/80">{{
                  lockReason(user, role.key)
                }}</span>
              </td>
              <td class="py-2 pr-4 text-center">
                <span v-if="isSelf(user)" class="text-xs text-ink/80">Not your own</span>
                <span v-else-if="!isActive(user)" class="text-xs text-ink/80">—</span>
                <button
                  v-else
                  type="button"
                  class="cursor-pointer text-sm underline"
                  :aria-expanded="VOTING?.id === user.id"
                  data-testid="voting-open"
                  @click="VOTING = VOTING?.id === user.id ? null : user"
                >
                  Voting rights
                </button>
              </td>
              <td class="py-2 pr-4 text-center">
                <span v-if="!isActive(user)" class="text-xs text-ink/80">—</span>
                <button
                  v-else
                  type="button"
                  class="cursor-pointer text-sm underline disabled:opacity-60"
                  :disabled="SAVING !== null"
                  :aria-label="`Make a password reset link for ${user.username}`"
                  data-testid="reset-make"
                  @click="resetLink(user)"
                >
                  Reset link
                </button>
              </td>
              <td class="py-2 pr-4 text-center">
                <span v-if="isSelf(user)" class="text-xs text-ink/80">Not your own</span>
                <span v-else-if="user.state === 'deleted'" class="text-xs text-ink/80"
                  >Deleted (final)</span
                >
                <button
                  v-else
                  type="button"
                  class="cursor-pointer text-sm underline disabled:opacity-60"
                  :disabled="SAVING !== null"
                  :aria-expanded="STATE?.user.id === user.id"
                  data-testid="state-open"
                  @click="STATE?.user.id === user.id ? (STATE = null) : openState(user)"
                >
                  {{ isActive(user) ? 'Suspend' : 'Lift suspension' }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <section
        v-if="STATE"
        class="mt-4 max-w-xl rounded-xl bg-card p-4"
        :aria-label="`${STATE.suspend ? 'Suspend' : 'Lift the suspension of'} ${STATE.user.username}`"
        data-testid="account-state-form"
      >
        <h3 class="font-bold">
          {{ STATE.suspend ? 'Suspend' : 'Lift the suspension of' }} {{ STATE.user.username }}
        </h3>
        <p class="mt-1 text-sm text-ink/80">
          {{
            STATE.suspend
              ? 'They are logged out everywhere and cannot log in, or be given roles, voting rights or a reset link, until the suspension is lifted. Their votes are kept but not counted.'
              : 'They can log in again with their old password.'
          }}
        </p>
        <label class="mt-3 block text-sm font-semibold" for="state-reason">
          Reason (kept in the moderation log; at least {{ MIN_REASON }} characters)
        </label>
        <textarea
          id="state-reason"
          v-model="STATE_REASON"
          maxlength="500"
          rows="2"
          class="mt-1 w-full rounded border border-ink/30 bg-white px-3 py-1.5"
          data-testid="state-reason"
        />
        <div class="mt-2 flex gap-3">
          <button
            type="button"
            class="cursor-pointer rounded px-4 py-1.5 font-semibold disabled:cursor-not-allowed disabled:opacity-50"
            :class="STATE.suspend ? 'bg-confidence-low/15 text-confidence-low' : 'bg-bar'"
            :disabled="SAVING !== null || !STATE_REASON_OK"
            data-testid="state-change"
            @click="changeState"
          >
            {{ STATE.suspend ? 'Suspend account' : 'Lift suspension' }}
          </button>
          <button type="button" class="cursor-pointer text-sm underline" @click="STATE = null">
            Cancel
          </button>
        </div>
      </section>

      <VotingRightsEditor
        v-if="VOTING"
        :key="VOTING.id"
        :user="VOTING"
        class="mt-4 max-w-xl"
        @close="VOTING = null"
      />

      <nav v-if="TOTAL > PAGE_SIZE" aria-label="Pages" class="mt-4 flex items-center gap-4">
        <button
          type="button"
          class="cursor-pointer rounded px-3 py-1 hover:bg-bar disabled:opacity-50"
          :disabled="!PAGES.previous || LOADING"
          @click="load(OFFSET - PAGE_SIZE)"
        >
          Previous
        </button>
        <span>{{ PAGES.from }}–{{ PAGES.to }} of {{ TOTAL }}</span>
        <button
          type="button"
          class="cursor-pointer rounded px-3 py-1 hover:bg-bar disabled:opacity-50"
          :disabled="!PAGES.next || LOADING"
          @click="load(OFFSET + PAGE_SIZE)"
        >
          Next
        </button>
      </nav>
    </template>
  </main>
</template>
