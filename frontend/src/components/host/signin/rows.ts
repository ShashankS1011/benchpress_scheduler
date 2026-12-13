// The rows of "Ways in" (design.md §5.2): password sign-in, the email link, then each provider by the name on its
// button, A to Z. A provider without keys has no switch, only "Add keys". With Google keys in Calendars and apps and
// no Google record yet, Google shows as a ready row whose switch opens the key dialog with those keys picked.
import { __ } from '@/i18n'
import { onlyWay, providerLabel, type LoginKey, type WaysState } from './guard'
import { providerIcon, type ProviderKind } from './providers'
import { signUpWords } from './signUps'

export interface WayRow {
  key: string
  label: string
  detail: string
  /** A plain icon class for the built-in ways; providers use their mark. */
  icon?: string
  mark?: string | null
  newPeople: string
  on: boolean
  /** No switch: the row ends in "Add keys". */
  needsKeys: boolean
  badge?: { tone: string; label: string }
  only: boolean
  editable: boolean
  ready?: boolean
  builtin?: 'password' | 'email_link'
  provider?: LoginKey
}

export interface RowsInput {
  state: WaysState
  signup: boolean | null
  googleClientId: string
}

function providerDetail(key: LoginKey, googleClientId: string): Pick<WayRow, 'detail' | 'badge' | 'needsKeys'> {
  const kind = key.social_login_provider === 'Custom' ? __('Custom provider') : key.social_login_provider === 'Frappe' ? __('Another site') : key.social_login_provider || ''
  if (!key.client_id || !key.client_secret) return { detail: kind, badge: { tone: 'warning', label: __('No keys yet') }, needsKeys: true }
  if (!key.base_url) return { detail: kind, badge: { tone: 'warning', label: __('Not shown: base address missing') }, needsKeys: false }
  if (key.social_login_provider === 'Google' && googleClientId && key.client_id === googleClientId) {
    return { detail: __('{0}, same keys as Calendars and apps', [kind]), needsKeys: false }
  }
  return { detail: __('{0}, keys saved', [kind]), needsKeys: false }
}

export function providerRow(key: LoginKey, input: RowsInput, only: string | null): WayRow {
  const kind = key.social_login_provider as ProviderKind
  const shownName = key.social_login_provider === 'Frappe' && providerLabel(key) === 'Frappe' ? __('Another site') : providerLabel(key)
  return {
    key: 'provider:' + key.name,
    label: shownName,
    mark: key.icon || providerIcon(kind),
    newPeople: signUpWords(key.sign_ups, input.signup),
    on: !!Number(key.enable_social_login),
    only: only === 'provider:' + key.name,
    // a "Frappe" record made elsewhere is never edited here; it can be turned off or removed in Desk
    editable: key.social_login_provider !== 'Frappe',
    provider: key,
    ...providerDetail(key, input.googleClientId),
  }
}

export function wayRows(input: RowsInput): WayRow[] {
  const { state } = input
  const only = onlyWay(state)
  const rows: WayRow[] = [
    {
      key: 'password',
      builtin: 'password',
      label: __('Password sign-in'),
      detail: __('Email and password'),
      icon: 'lucide-lock',
      newPeople: '',
      on: state.password,
      needsKeys: false,
      only: only === 'password',
      editable: false,
    },
    {
      key: 'email_link',
      builtin: 'email_link',
      label: __('Sign-in link by email'),
      detail: __('A one-time link, no password'),
      icon: 'lucide-mail',
      newPeople: '',
      on: state.emailLink,
      needsKeys: false,
      only: only === 'email_link',
      editable: false,
    },
  ]
  const providers = state.keys.map((key) => providerRow(key, input, only))
  if (input.googleClientId && !state.keys.some((key) => key.name === 'google')) {
    providers.push({
      key: 'ready:google',
      label: 'Google',
      detail: '',
      mark: providerIcon('Google'),
      newPeople: '',
      on: false,
      needsKeys: false,
      only: false,
      editable: false,
      ready: true,
      badge: { tone: 'success', label: __('Ready: the keys from Calendars and apps') },
    })
  }
  providers.sort((first, second) => first.label.localeCompare(second.label, undefined, { sensitivity: 'base' }))
  return [...rows, ...providers]
}
