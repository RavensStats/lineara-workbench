<script setup>
import { onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { communityApi } from '../composables/communityApi'

const props = defineProps({
  analysisId: { type: Number, required: true },
  filename: { type: String, default: 'Tablet analysis' },
  discussionId: { type: Number, default: null },
  symbol: { type: Object, default: null },
  autoOpen: { type: Boolean, default: false },
})
const emit = defineEmits(['cancel'])
const router = useRouter()
const route = useRoute()
const editing = ref(false)

function cancelEditing() {
  editing.value = false
  emit('cancel')
}
const title = ref('')
// The uploader's explicit choice: off means only logged-in members see the image.
const imagePublic = ref(false)
const sharedId = ref(null)
const pending = ref(false)
const error = ref('')
let requestId = 0
function defaultTitle() {
  if (!props.symbol) return props.filename.slice(0, 160)
  const sign = props.symbol
  return (sign.sign ? sign.reading || sign.label || sign.sign : `symbol-${sign.id}`).slice(0, 160)
}

watch(
  () => [props.analysisId, props.discussionId, props.symbol?.id],
  () => {
    requestId++
    editing.value = props.autoOpen
    pending.value = false
    error.value = ''
    title.value = defaultTitle()
    imagePublic.value = false
    sharedId.value = props.discussionId
  },
  { immediate: true },
)
onBeforeUnmount(() => {
  requestId++
})

async function share() {
  if (pending.value || !title.value.trim()) return
  const request = ++requestId
  pending.value = true
  error.value = ''
  try {
    const discussion = await communityApi('/discussions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        analysis_id: props.analysisId,
        title: title.value.trim(),
        image_public: imagePublic.value,
        ...(props.symbol ? { sign_id: props.symbol.id } : {}),
      }),
    })
    if (request === requestId) {
      sharedId.value = discussion.id
      if (props.symbol) await router.push(`/community/${discussion.id}`)
    }
  } catch (failure) {
    if (request !== requestId) return
    if (failure.status === 401) {
      await router.push({ path: '/login', query: { redirect: route.fullPath } })
    } else error.value = failure.message
  } finally {
    if (request === requestId) pending.value = false
  }
}
</script>

<template>
  <section
    class="mt-6 border-t border-ink/10 pt-6"
    :aria-label="symbol ? 'Share symbol' : 'Share analysis'"
  >
    <RouterLink v-if="sharedId" :to="`/community/${sharedId}`" class="font-semibold underline"
      >View discussion →</RouterLink
    >
    <template v-else>
      <button
        v-if="!editing"
        type="button"
        class="cursor-pointer rounded bg-bar px-5 py-2 hover:brightness-95"
        @click="editing = true"
      >
        Share with community
      </button>
      <form v-else class="space-y-3" @submit.prevent="share">
        <p v-if="symbol" class="text-sm text-ink/80">
          This symbol’s image and model reading, your username and the tablet name will be shown in
          the community. Private history comments will stay private.
        </p>
        <p v-else class="text-sm text-ink/80">
          Your tablet image and analysis will be shown in the community. Private history comments
          will stay private. Photo metadata (such as location) was removed when you uploaded it.
        </p>
        <label class="block font-semibold">
          Discussion title
          <input
            v-model="title"
            :autofocus="autoOpen"
            maxlength="160"
            required
            :disabled="pending"
            class="mt-2 block w-full rounded border border-ink/30 bg-white px-3 py-2 font-normal"
          />
        </label>
        <label class="flex items-start gap-2 text-sm">
          <input v-model="imagePublic" type="checkbox" :disabled="pending" class="mt-1" />
          <span
            >Also show the {{ symbol ? 'symbol image' : 'tablet image' }} to visitors who are not
            logged in. Leave this off to show it to logged-in members only.</span
          >
        </label>
        <div class="flex gap-4">
          <button
            type="submit"
            :disabled="pending || !title.trim()"
            class="cursor-pointer rounded bg-bar px-5 py-2 disabled:opacity-50"
          >
            {{ pending ? 'Sharing…' : 'Publish discussion' }}
          </button>
          <button type="button" :disabled="pending" class="underline" @click="cancelEditing">
            Cancel
          </button>
        </div>
        <p v-if="error" role="alert" class="text-conf-low">{{ error }}</p>
      </form>
    </template>
  </section>
</template>
