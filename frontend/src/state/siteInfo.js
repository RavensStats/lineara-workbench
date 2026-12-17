// Facts about this deployment, from the build environment. The deploy build sets
// VITE_SOURCE_URL (the repository) and VITE_SOURCE_COMMIT (the commit it built), so the footer can
// link to the exact source that is running: Ultralytics is AGPL-3.0, which asks a network service
// to offer its users the source of the version they use. VITE_CONTACT_EMAIL is the operator's
// address for privacy, takedown and moderation questions.

export const SITE_NAME = 'Linear A Workbench'
export const REPOSITORY_URL = 'https://github.com/RavensStats/lineara-workbench'

const COMMIT = /^[0-9a-f]{7,40}$/i

/** The source link and its label: the exact commit when the build knows it, else the repository. */
export function sourceLink(env = import.meta.env) {
  const repository = (env.VITE_SOURCE_URL || REPOSITORY_URL).replace(/\/+$/, '')
  const commit = (env.VITE_SOURCE_COMMIT || '').trim()
  if (COMMIT.test(commit)) {
    return { href: `${repository}/tree/${commit}`, commit: commit.slice(0, 12) }
  }
  return { href: repository, commit: '' }
}

/** The contact address, or '' when the deployment has not set one. */
export function contactEmail(env = import.meta.env) {
  const address = (env.VITE_CONTACT_EMAIL || '').trim()
  return /^[^\s@]+@[^\s@]+$/.test(address) ? address : ''
}
