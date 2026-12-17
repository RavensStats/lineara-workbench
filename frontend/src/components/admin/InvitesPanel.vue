<script setup>
// Invite-only sign-up (REGISTRATION_MODE=invite): pending requests to approve or reject, invite
// links made for an email address, and the invites so far by state. A link holds its token and
// is shown only once, when it is made: the server keeps only the token's hash.
import { onMounted, ref, watch } from 'vue'
import { sessionFetch } from '../../state/session'

const STATES = ['active', 'used', 'revoked', 'expired']

const REQUESTS = ref([])
const INVITES = ref([])
const STATE = ref('active')
const EMAIL = ref('')
const LINK = ref(null) // { email, link, emailed } of the invite made last
const COPIED = ref(false)
const BUSY = ref(false)
const ERROR = ref('')
const NOTE = ref('') // what the last decision did, when it made no link

const failure = (error) =>
  error instanceof TypeError
    ? "Couldn't reach the server. Check your connection and try again."
    : error.message

async function detail(response, fallback) {
  const body = await response.json().catch(() => null)
  return typeof body?.detail === 'string' ? body.detail : fallback
}

const absolute = (link) => (link.startsWith('/') ? `${window.location.origin}${link}` : link)
const day = (stamp) => (stamp ? new Date(stamp).toLocaleDateString() : '')

async function loadRequests() {
  const response = await sessionFetch('/api/admin/invite-requests?status=pending')
  if (!response.ok) throw new Error(await detail(response, 'Invite requests could not be loaded.'))
  REQUESTS.value = (await response.json()).items
}

async function loadInvites() {
  const response = await sessionFetch(`/api/admin/invites?status=${STATE.value}`)
  if (!response.ok) throw new Error(await detail(response, 'Invites could not be loaded.'))
  INVITES.value = (await response.json()).items
}

async function run(work) {
  BUSY.value = true
  ERROR.value = ''
  NOTE.value = ''
  try {
    await work()
  } catch (error) {
    ERROR.value = failure(error)
  } finally {
    BUSY.value = false
  }
}

function showLink(made) {
  LINK.value = { email: made.invite.email, link: absolute(made.link), emailed: made.emailed }
  COPIED.value = false
}

const decide = (request, verdict) =>
  run(async () => {
    const response = await sessionFetch(`/api/admin/invite-requests/${request.id}/${verdict}`, {
      method: 'POST',
    })
    if (!response.ok) throw new Error(await detail(response, 'The request could not be decided.'))
    const decision = await response.json()
    if (decision.invite) showLink(decision.invite)
    else if (verdict === 'approve')
      NOTE.value = `${request.email} already has an account, so no invite link was made.`
    await Promise.all([loadRequests(), loadInvites()])
  })

const create = () =>
  run(async () => {
    const response = await sessionFetch('/api/admin/invites', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email: EMAIL.value.trim() }),
    })
    if (!response.ok) {
      throw new Error(
        response.status === 422
          ? 'Please enter a valid email address.'
          : await detail(response, 'The invite could not be made.'),
      )
    }
    showLink(await response.json())
    EMAIL.value = ''
    await loadInvites()
  })

const revoke = (invite) =>
  run(async () => {
    const response = await sessionFetch(`/api/admin/invites/${invite.id}/revoke`, {
      method: 'POST',
    })
    if (!response.ok) throw new Error(await detail(response, 'The invite could not be revoked.'))
    await loadInvites()
  })

async function copy() {
  try {
    await navigator.clipboard.writeText(LINK.value.link)
    COPIED.value = true
  } catch {
    ERROR.value = 'Copying failed: select the link and copy it.'
  }
}

watch(STATE, () => run(loadInvites))
onMounted(() => run(() => Promise.all([loadRequests(), loadInvites()])))
</script>

<template>
  <section class="mt-6 rounded-2xl bg-card p-5" aria-labelledby="invites-h" data-testid="invites">
    <h2 id="invites-h" class="text-xl font-bold">Invites</h2>
    <p class="mt-1 text-sm text-ink/80">
      Registration is by invitation. An invite link works once, for its email address, for 7 days.
    </p>
    <p v-if="ERROR" role="alert" class="mt-3 text-confidence-low" data-testid="invites-error">
      {{ ERROR }}
    </p>
    <p v-if="NOTE" role="status" class="mt-3 text-sm" data-testid="invites-note">{{ NOTE }}</p>

    <h3 class="mt-4 font-semibold">Requests</h3>
    <p v-if="!REQUESTS.length" class="mt-1 text-sm text-ink/80" data-testid="invite-requests-none">
      No requests are waiting.
    </p>
    <ul v-else class="mt-2 divide-y divide-ink/10" data-testid="invite-requests">
      <li
        v-for="request in REQUESTS"
        :key="request.id"
        class="flex flex-wrap items-start justify-between gap-3 py-2"
        data-testid="invite-request"
      >
        <div class="min-w-0">
          <span class="font-semibold">{{ request.name }}</span>
          <span class="block text-sm text-ink/80"
            >{{ request.email }} · {{ day(request.created_at) }}</span
          >
          <span
            v-if="request.has_account"
            class="block text-sm font-semibold"
            data-testid="invite-request-has-account"
            >Already has an account: approving makes no link.</span
          >
          <span v-if="request.reason" class="block text-sm break-words">{{ request.reason }}</span>
        </div>
        <div class="flex gap-2">
          <button
            type="button"
            class="cursor-pointer rounded bg-bar px-3 py-1 font-semibold hover:brightness-95 disabled:opacity-60"
            :disabled="BUSY"
            data-testid="invite-approve"
            @click="decide(request, 'approve')"
          >
            Approve
          </button>
          <button
            type="button"
            class="cursor-pointer rounded border border-ink/30 px-3 py-1 hover:bg-ink/5 disabled:opacity-60"
            :disabled="BUSY"
            data-testid="invite-reject"
            @click="decide(request, 'reject')"
          >
            Reject
          </button>
        </div>
      </li>
    </ul>

    <h3 class="mt-5 font-semibold">Create invite link</h3>
    <form class="mt-2 flex flex-wrap items-end gap-3" @submit.prevent="create">
      <label class="flex flex-col gap-1 text-sm" for="invite-email">
        Email
        <input
          id="invite-email"
          v-model="EMAIL"
          type="email"
          maxlength="255"
          required
          placeholder="name@example.org"
          class="w-72 rounded border border-ink/30 bg-white px-3 py-2"
          data-testid="invite-email"
        />
      </label>
      <button
        type="submit"
        class="cursor-pointer rounded bg-bar px-4 py-2 font-semibold hover:brightness-95 disabled:opacity-60"
        :disabled="BUSY"
        data-testid="invite-create"
      >
        Create invite link
      </button>
    </form>

    <div
      v-if="LINK"
      class="mt-3 rounded-lg bg-accent/10 p-3"
      role="status"
      data-testid="invite-link"
    >
      <p class="text-sm">
        Invite for <span class="font-semibold">{{ LINK.email }}</span
        >{{ LINK.emailed ? ' (also sent by email)' : '' }}. Copy it now: it is not shown again.
      </p>
      <div class="mt-2 flex flex-wrap items-center gap-2">
        <input
          :value="LINK.link"
          readonly
          aria-label="Invite link"
          class="min-w-0 flex-1 rounded border border-ink/30 bg-white px-3 py-1.5 font-mono text-sm"
          data-testid="invite-link-url"
          @focus="$event.target.select()"
        />
        <button
          type="button"
          class="cursor-pointer rounded border border-ink/30 px-3 py-1.5 hover:bg-ink/5"
          data-testid="invite-copy"
          @click="copy"
        >
          {{ COPIED ? 'Copied' : 'Copy' }}
        </button>
      </div>
    </div>

    <div class="mt-5 flex flex-wrap items-center justify-between gap-3">
      <h3 class="font-semibold">Invites</h3>
      <label class="flex items-center gap-2 text-sm">
        Show
        <select
          v-model="STATE"
          class="rounded border border-ink/30 bg-white px-2 py-1"
          data-testid="invite-state"
        >
          <option v-for="state in STATES" :key="state" :value="state">{{ state }}</option>
        </select>
      </label>
    </div>
    <p v-if="!INVITES.length" class="mt-1 text-sm text-ink/80" data-testid="invites-none">
      No {{ STATE }} invites.
    </p>
    <table v-else class="mt-2 w-full border-collapse text-left text-sm" data-testid="invite-list">
      <caption class="sr-only">
        Invites
      </caption>
      <thead>
        <tr class="border-b border-ink/20">
          <th scope="col" class="py-1.5 pr-3">Email</th>
          <th scope="col" class="py-1.5 pr-3">Status</th>
          <th scope="col" class="py-1.5 pr-3">Made</th>
          <th scope="col" class="py-1.5 pr-3">Expires</th>
          <th scope="col" class="py-1.5"><span class="sr-only">Actions</span></th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="invite in INVITES"
          :key="invite.id"
          class="border-b border-ink/10"
          data-testid="invite-row"
        >
          <td class="py-1.5 pr-3">{{ invite.email }}</td>
          <td class="py-1.5 pr-3" data-testid="invite-status">
            {{ invite.status }}<span v-if="invite.used_by"> by {{ invite.used_by }}</span>
          </td>
          <td class="py-1.5 pr-3">{{ day(invite.created_at) }}</td>
          <td class="py-1.5 pr-3">{{ day(invite.expires_at) }}</td>
          <td class="py-1.5 text-right">
            <button
              v-if="invite.status === 'active'"
              type="button"
              class="cursor-pointer text-confidence-low underline disabled:opacity-60"
              :disabled="BUSY"
              data-testid="invite-revoke"
              @click="revoke(invite)"
            >
              Revoke
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </section>
</template>
