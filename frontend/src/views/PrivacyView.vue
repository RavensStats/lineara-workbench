<script setup>
// The privacy notice, in plain English. Points marked "to confirm" wait for the university's data
// protection office: who the controller is and the legal bases are judgement calls, not settled.
import { contactEmail, SITE_NAME } from '../state/siteInfo'

const CONTACT = contactEmail()

const DATA = [
  {
    what: 'Your account: username, email address, password (stored only as a hash), roles and when you joined',
    why: 'To let you log in and to show who wrote what',
    who: 'Your email: you and the site administrators. Your username: other members, and anyone who can see your public contributions',
    kept: 'Until you delete your account',
  },
  {
    what: 'Your login session (a random token, stored as a hash, and its expiry)',
    why: 'To keep you logged in',
    who: 'Nobody; the server only checks it',
    kept: 'Until you log out or it expires; expired sessions are removed',
  },
  {
    what: 'Tablet photos you upload, their file names and the model’s reading',
    why: 'To read the tablet for you',
    who: 'You, and people you share the copy with. A photo becomes visible to others only if you choose to share it when you start a discussion about it. Location and camera details (EXIF) are removed when a photo is saved',
    kept: 'Until you delete your account',
  },
  {
    what: 'Your private notes on an analysis',
    why: 'Your own notes',
    who: 'Only you',
    kept: 'Until you delete them or your account',
  },
  {
    what: 'Box edits, comments, discussions, sign annotations, votes and corrections',
    why: 'Scholarly work with other members, and the history of who changed what',
    who: 'Depends on where you post: a shared copy’s comments go to the people it is shared with; community discussions and sign annotations go to members (or to everyone, if the site makes the community public)',
    kept: 'Kept as part of the scholarly record; see "Deleting your account"',
  },
  {
    what: 'Released editions, with their contributors’ names',
    why: 'Credit and stable citations',
    who: 'Anyone; releases are public and can be downloaded',
    kept: 'Permanently, as published editions',
  },
  {
    what: 'Notifications to you (they may quote a comment and name its author)',
    why: 'To tell you about replies, mentions and shares',
    who: 'Only you',
    kept: 'Until you delete your account',
  },
  {
    what: 'Which signs you have seen, your bookmarks',
    why: 'The "new" bubbles and your bookmark list',
    who: 'Only you',
    kept: 'Until you delete your account',
  },
  {
    what: 'An invite request: name, email address and your reason',
    why: 'To decide whether to invite you',
    who: 'The site administrators',
    kept: 'Until the request is answered; refused requests are deleted',
  },
  {
    what: 'Your IP address, the page you asked for and your browser type',
    why: 'Limiting abuse (in memory, minutes only) and server logs for running the site securely',
    who: 'The site operator',
    kept: 'Rate-limit counts: minutes. Server logs: a short, limited period',
  },
]

const PROCESSORS = [
  ['Oracle Cloud', 'hosts the server, the database and uploaded photos (in Europe)'],
  [
    'GitHub',
    'keeps backups of the database (United States, under the EU-US and Swiss-US Data Privacy Frameworks)',
  ],
  [
    'Brevo',
    'if enabled, sends emails such as invitations (France); it receives only your email address and the message',
  ],
  ['UptimeRobot', 'checks from outside that the site is up; it receives no personal data'],
]
</script>

<template>
  <main class="mx-auto flex max-w-3xl flex-col gap-8 px-6 py-12 leading-relaxed">
    <header class="flex flex-col gap-2">
      <h1 class="text-3xl font-bold">Privacy notice</h1>
      <p>
        This page explains what {{ SITE_NAME }} stores about you, why, who can see it and how long
        it is kept. It is written to follow the Swiss Federal Act on Data Protection and the EU
        General Data Protection Regulation (GDPR).
      </p>
    </header>

    <section aria-labelledby="who" class="flex flex-col gap-2">
      <h2 id="who" class="text-xl font-bold">Who is responsible</h2>
      <p>
        The site is run by the maintainer of the
        <a href="https://github.com/RavensStats/lineara-workbench" class="underline" rel="noopener"
          >Linear A Workbench project</a
        >, a student project at the University of Fribourg, Switzerland. Whether the student or the
        university is the controller of your data is
        <strong>to be confirmed with the university’s data protection office</strong>; this notice
        will name the controller once that is settled.
      </p>
      <p v-if="CONTACT">
        Contact for anything on this page:
        <a :href="`mailto:${CONTACT}`" class="underline" data-testid="privacy-contact">{{
          CONTACT
        }}</a
        >.
      </p>
      <p v-else data-testid="privacy-contact-missing">
        A contact address for privacy questions will be published here before the site opens.
      </p>
    </section>

    <section aria-labelledby="data" class="flex flex-col gap-3">
      <h2 id="data" class="text-xl font-bold">What we store</h2>
      <ul class="flex flex-col gap-3" data-testid="privacy-data">
        <li v-for="item in DATA" :key="item.what" class="rounded-xl bg-card p-4">
          <p class="font-semibold">{{ item.what }}</p>
          <dl class="mt-1 grid gap-x-3 gap-y-1 text-sm sm:grid-cols-[8rem_1fr]">
            <dt class="font-semibold">Why</dt>
            <dd>{{ item.why }}</dd>
            <dt class="font-semibold">Who sees it</dt>
            <dd>{{ item.who }}</dd>
            <dt class="font-semibold">How long</dt>
            <dd>{{ item.kept }}</dd>
          </dl>
        </li>
      </ul>
      <p>
        We use your data only to run the site. There is no advertising, no analytics and no
        tracking. The model’s reading of a tablet is a suggestion for you to check; no decision
        about you is made automatically.
      </p>
    </section>

    <section aria-labelledby="basis" class="flex flex-col gap-2">
      <h2 id="basis" class="text-xl font-bold">Why we may use it</h2>
      <p>
        Your account, uploads and private notes are needed to provide the service you asked for.
        Keeping the public scholarly record intact (who contributed to an edition, the history of a
        reading) and protecting the site from abuse are legitimate interests. These legal bases are
        <strong>to be confirmed with the university’s data protection office</strong>.
      </p>
    </section>

    <section aria-labelledby="public" class="flex flex-col gap-2">
      <h2 id="public" class="text-xl font-bold">What is public</h2>
      <p>
        Anyone, without an account, can see the corpus, released editions (with their contributors’
        usernames) and their downloads. Community discussions and sign annotations are for members
        unless the site is set to show them publicly. A photo you uploaded is shown to others only
        if you choose to share it.
      </p>
    </section>

    <section aria-labelledby="processors" class="flex flex-col gap-2">
      <h2 id="processors" class="text-xl font-bold">Services we use</h2>
      <ul class="list-disc pl-6" data-testid="privacy-processors">
        <li v-for="[name, role] in PROCESSORS" :key="name">
          <strong>{{ name }}</strong> {{ role }}.
        </li>
      </ul>
    </section>

    <section aria-labelledby="browser" class="flex flex-col gap-2">
      <h2 id="browser" class="text-xl font-bold">Cookies and browser storage</h2>
      <p>
        One cookie keeps you logged in. Your browser also remembers a few preferences, recently
        opened tablets and which tutorials you have watched. All of these are needed for the site to
        work, so there is no cookie banner. Nothing is shared with other websites.
      </p>
    </section>

    <section aria-labelledby="deletion" class="flex flex-col gap-2">
      <h2 id="deletion" class="text-xl font-bold">Deleting your account</h2>
      <p>
        You can delete your account yourself on your profile page. We then delete your email
        address, sessions, notifications, private copies, uploaded photos, private notes and invite
        requests.
      </p>
      <p>
        Your public scholarly contributions (comments, edits to shared editions, released editions)
        stay, but your username in them is replaced with “former-member” and a number. This keeps
        other scholars’ editions and citations intact. Copies already downloaded or cited elsewhere
        cannot be recalled. Backups are replaced over time, so deleted data disappears from them
        when they expire. Whether keeping pseudonymised contributions is allowed in every case is
        <strong>to be confirmed with the university’s data protection office</strong>.
      </p>
    </section>

    <section aria-labelledby="rights" class="flex flex-col gap-2">
      <h2 id="rights" class="text-xl font-bold">Your rights</h2>
      <p>
        You can ask for a copy of your data, ask us to correct or delete it, or object to how we use
        it<template v-if="CONTACT"
          >, by writing to
          <a :href="`mailto:${CONTACT}`" class="underline">{{ CONTACT }}</a></template
        >. You can also complain to the Swiss Federal Data Protection and Information Commissioner
        (FDPIC), or to the data protection authority of your EU country.
      </p>
    </section>
  </main>
</template>
