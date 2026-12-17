<script setup>
// Community guidelines: what to post, what not to, and how removal and appeals work.
import { contactEmail } from '../state/siteInfo'

const CONTACT = contactEmail()
</script>

<template>
  <main class="mx-auto flex max-w-3xl flex-col gap-8 px-6 py-12 leading-relaxed">
    <header class="flex flex-col gap-2">
      <h1 class="text-3xl font-bold">Community guidelines</h1>
      <p>
        This is a workbench for scholars reading Linear A. Discussions, comments, sign annotations
        and editions are part of a shared scholarly record, so please write as you would in a
        seminar.
      </p>
    </header>

    <section aria-labelledby="do" class="flex flex-col gap-2">
      <h2 id="do" class="text-xl font-bold">Please do</h2>
      <ul class="list-disc pl-6">
        <li>Keep to the inscriptions, the signs and the readings.</li>
        <li>Disagree with readings, not with people. Give your reasons and sources.</li>
        <li>
          Credit other people’s work, including the SigLA drawings and transcriptions the site uses.
        </li>
        <li>
          Upload only photos you are allowed to share, and check them for people or private details
          first.
        </li>
      </ul>
    </section>

    <section aria-labelledby="dont" class="flex flex-col gap-2">
      <h2 id="dont" class="text-xl font-bold">Please don’t</h2>
      <ul class="list-disc pl-6">
        <li>Harass, insult or threaten anyone, or post hateful content.</li>
        <li>
          Post other people’s personal data, such as addresses, phone numbers or photos of them.
        </li>
        <li>
          Post spam, advertising, or anything illegal, including material that infringes copyright.
        </li>
        <li>Pretend to be someone else, or use more than one account to vote.</li>
      </ul>
    </section>

    <section aria-labelledby="moderation" class="flex flex-col gap-2">
      <h2 id="moderation" class="text-xl font-bold">What moderators do</h2>
      <p>
        You can delete your own comments and the discussions you started. Administrators can remove
        any comment or annotation that breaks these guidelines; a removed item is replaced with a
        short note saying it was removed, and every removal is recorded. Accounts that keep breaking
        the guidelines can lose access. Released editions are not deleted, so that citations keep
        working.
      </p>
    </section>

    <section aria-labelledby="report" class="flex flex-col gap-2">
      <h2 id="report" class="text-xl font-bold">Reporting a problem or appealing</h2>
      <p v-if="CONTACT">
        To report something, or to ask us to reconsider a removal, write to
        <a :href="`mailto:${CONTACT}`" class="underline" data-testid="guidelines-contact">{{
          CONTACT
        }}</a>
        with a link to the page. Please say what the problem is; we aim to reply within a few days.
      </p>
      <p v-else>
        A contact address for reports and appeals will be published here before the site opens.
      </p>
      <p>
        How we handle your data is explained in the
        <RouterLink to="/privacy" class="underline">privacy notice</RouterLink>.
      </p>
    </section>
  </main>
</template>
