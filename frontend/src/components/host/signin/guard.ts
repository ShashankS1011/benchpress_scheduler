// The lock-out guard on the screen (design.md §2.2). A way in is password sign-in, the email link, LDAP, or a
// provider the sign-in page shows: on, with a client ID, a base address and a stored secret (frappe/www/login.py).
// Before a change that can lower the count, the screen judges it here: refuse at 0, ask before password goes off,
// else save. The server refuses the same changes (benchpress_scheduler/sign_in_guard.py); this says it before the click.
import { __ } from '@/i18n'

export interface LoginKey {
  name: string
  social_login_provider?: string | null
  provider_name?: string | null
  enable_social_login?: number | boolean | null
  client_id?: string | null
  base_url?: string | null
  /** Frappe answers a stored secret masked ("****"): non-empty means one is stored. */
  client_secret?: string | null
  sign_ups?: string | null
  icon?: string | null
  redirect_url?: string | null
}

export interface WaysState {
  password: boolean
  emailLink: boolean
  ldap: boolean
  keys: LoginKey[]
}

export type Change =
  | { kind: 'password'; on: boolean }
  | { kind: 'email_link'; on: boolean }
  | { kind: 'provider'; name: string; values: Partial<LoginKey> }
  | { kind: 'remove'; name: string }

export type Verdict = { verdict: 'refuse'; way: string } | { verdict: 'confirm'; ways: string[] } | { verdict: 'save' }

export interface Way {
  key: string
  label: string
  /** The way inside a sentence ("People then sign in with {0} only"). */
  phrase: string
}

export function isShown(key: LoginKey): boolean {
  return !!(Number(key.enable_social_login) && key.client_id && key.base_url && key.client_secret)
}

export function providerLabel(key: LoginKey): string {
  return key.provider_name || key.name
}

export function waysIn(state: WaysState): Way[] {
  const ways: Way[] = []
  if (state.password) ways.push({ key: 'password', label: __('Password sign-in'), phrase: __('email and password') })
  if (state.emailLink) ways.push({ key: 'email_link', label: __('Sign-in link by email'), phrase: __('a sign-in link by email') })
  if (state.ldap) ways.push({ key: 'ldap', label: __('LDAP sign-in'), phrase: __('LDAP sign-in') })
  for (const key of state.keys) if (isShown(key)) ways.push({ key: 'provider:' + key.name, label: providerLabel(key), phrase: providerLabel(key) })
  return ways
}

export function applyChange(state: WaysState, change: Change): WaysState {
  if (change.kind === 'password') return { ...state, password: change.on }
  if (change.kind === 'email_link') return { ...state, emailLink: change.on }
  if (change.kind === 'remove') return { ...state, keys: state.keys.filter((key) => key.name !== change.name) }
  return { ...state, keys: state.keys.map((key) => (key.name === change.name ? { ...key, ...change.values } : key)) }
}

export function judge(state: WaysState, change: Change): Verdict {
  const before = waysIn(state)
  const after = waysIn(applyChange(state, change))
  if (!after.length && before.length) {
    const lost = before.find((way) => !after.some((left) => left.key === way.key)) || before[0]
    return { verdict: 'refuse', way: lost.label }
  }
  if (change.kind === 'password' && !change.on && state.password && after.length) return { verdict: 'confirm', ways: after.map((way) => way.phrase) }
  return { verdict: 'save' }
}

/** The one way left, for the "Only way in" badge; null while there are more (or none). */
export function onlyWay(state: WaysState): string | null {
  const ways = waysIn(state)
  return ways.length === 1 ? ways[0].key : null
}

export function joinWords(words: string[]): string {
  if (typeof Intl !== 'undefined' && 'ListFormat' in Intl) {
    const lang = document.documentElement.lang || 'en'
    return new Intl.ListFormat(lang, { style: 'long', type: 'conjunction' }).format(words)
  }
  return words.join(', ')
}

export function refusalText(way: string): string {
  return __('{0} is the only way in now. Turn on another way first: with every way off, nobody can sign in, site administrators included.', [way])
}

export function raceText(way: string): string {
  return __('Not saved. The sign-in settings changed in another window, so {0} is the only way in now. It stays on.', [way])
}

export function passwordOffText(ways: string[]): string {
  return __(
    'People then sign in with {0} only, site administrators included. Check first that your own account gets in: copy the sign-in address, open it in a private window and try it.',
    [joinWords(ways)],
  )
}
