// Frappe's own records behind Settings › Sign-in, read and saved through frappe.client and frappe-ui resources only
// (docs/login-override/SIGN-IN-API.md; owner, 12 Dec 2026: no endpoint of ours). Shared by the list, the key dialog
// and the Custom provider page, so a save in one shows in the others.
//   System Settings  disable_user_pass_login (inverted), login_with_email_link
//   LDAP Settings    enabled (counted as a way in, set up elsewhere)
//   Social Login Key one record per provider
//   Google Settings  client_id (the Calendars and apps keys, reusable for Google sign-in)
//   Website Settings disable_signup (inverted; Website Manager may change it)
// All but Website Settings are System Manager only, as is the section (lib/settings.ts `staff`).
import { reactive } from 'vue'
import { createListResource, createResource } from 'frappe-ui'
import { applyChange, judge, raceText, refusalText, waysIn, type Change, type LoginKey, type WaysState } from './guard'

const SYSTEM = 'System Settings'
const KEY = 'Social Login Key'
const WEBSITE = 'Website Settings'
const GOOGLE = 'Google Settings'
export const KEY_FIELDS = [
  'name',
  'social_login_provider',
  'provider_name',
  'enable_social_login',
  'client_id',
  'base_url',
  'client_secret',
  'sign_ups',
  'icon',
  'redirect_url',
]

const keyList = createListResource<LoginKey>({ doctype: KEY, fields: KEY_FIELDS, orderBy: 'name asc', pageLength: 100 })
const systemValues = createResource<{ disable_user_pass_login?: number; login_with_email_link?: number }>({ url: 'frappe.client.get_value', method: 'GET' })
const ldapValue = createResource<number | null>({ url: 'frappe.client.get_single_value', method: 'GET' })
const googleValue = createResource<string | null>({ url: 'frappe.client.get_single_value', method: 'GET' })
const signupValue = createResource<number | null>({ url: 'frappe.client.get_single_value', method: 'GET' })
const websitePermission = createResource<{ has_permission: boolean }>({ url: 'frappe.client.has_permission', method: 'GET' })
const keyDetails = createResource<Record<string, any>>({ url: 'frappe.client.get_value', method: 'GET' })
const setValue = createResource<Record<string, any>>({ url: 'frappe.client.set_value' })
const insertDoc = createResource<Record<string, any>>({ url: 'frappe.client.insert' })
const deleteDoc = createResource({ url: 'frappe.client.delete' })
const password = createResource<string>({ url: 'frappe.client.get_password', method: 'GET' })
// Frappe's fixed addresses for a named provider (SocialLoginKey.get_social_login_provider) on an unsaved record
const providerDefaults = createResource<Record<string, any>>({ url: '/api/method/run_doc_method' })

export const records = reactive({
  password: true,
  emailLink: false,
  ldap: false,
  keys: [] as LoginKey[],
  googleClientId: '',
  /** Website Settings sign-up; null when this person may not read it (Website Settings is Website Manager's only). */
  signup: null as boolean | null,
  /** Only a Website Manager may change it; otherwise the New accounts switch does not show. */
  canChangeSignup: false,
})

export function waysState(): WaysState {
  return { password: records.password, emailLink: records.emailLink, ldap: records.ldap, keys: records.keys }
}

/** Everything the guard counts, read again. */
export async function loadWays(): Promise<WaysState> {
  const [system, ldap] = await Promise.all([
    systemValues.submit({ doctype: SYSTEM, fieldname: ['disable_user_pass_login', 'login_with_email_link'] }),
    ldapValue.submit({ doctype: 'LDAP Settings', field: 'enabled' }),
    keyList.reload(),
  ])
  records.password = !Number(system?.disable_user_pass_login)
  records.emailLink = !!Number(system?.login_with_email_link)
  records.ldap = !!Number(ldap)
  records.keys = [...(keyList.data || [])]
  return waysState()
}

async function loadSignup() {
  const permission = await websitePermission.submit({ doctype: WEBSITE, docname: WEBSITE, perm_type: 'write' })
  records.canChangeSignup = !!permission?.has_permission
  records.signup = records.canChangeSignup ? !Number((await signupValue.submit({ doctype: WEBSITE, field: 'disable_signup' })) ?? 1) : null
}

export async function loadAll() {
  const [, google] = await Promise.all([loadWays(), googleValue.submit({ doctype: GOOGLE, field: 'client_id' }), loadSignup()])
  records.googleClientId = String(google || '')
}

export type GuardOutcome = { ok: true; confirm?: string[] } | { ok: false; text: string }

/** Judge a change on what the screen shows, then on the records read again (another window may have changed them). */
export async function checkChange(change: Change): Promise<GuardOutcome> {
  const shown = waysState()
  const onScreen = judge(shown, change)
  if (onScreen.verdict === 'refuse') return { ok: false, text: refusalText(onScreen.way) }
  if (onScreen.verdict === 'save' && !lowers(shown, change)) return { ok: true }
  const fresh = judge(await loadWays(), change)
  if (fresh.verdict === 'refuse') return { ok: false, text: raceText(fresh.way) }
  return fresh.verdict === 'confirm' ? { ok: true, confirm: fresh.ways } : { ok: true }
}

function lowers(state: WaysState, change: Change): boolean {
  return waysIn(applyChange(state, change)).length < waysIn(state).length
}

/** The words for a save the server refused because it would leave no way in (sign_in_guard.LastWayInError). */
export async function refusedSave(error: unknown): Promise<string | null> {
  if ((error as { exc_type?: string })?.exc_type !== 'LastWayInError') return null
  const ways = waysIn(await loadWays())
  return raceText(ways[0]?.label || '')
}

export async function saveSystem(values: { disable_user_pass_login?: number; login_with_email_link?: number }) {
  const doc = await setValue.submit({ doctype: SYSTEM, name: SYSTEM, fieldname: values })
  records.password = !Number(doc?.disable_user_pass_login)
  records.emailLink = !!Number(doc?.login_with_email_link)
}

export async function saveSignup(on: boolean) {
  const doc = await setValue.submit({ doctype: WEBSITE, name: WEBSITE, fieldname: { disable_signup: on ? 0 : 1 } })
  records.signup = !Number(doc?.disable_signup ?? (on ? 0 : 1))
}

function keepKey(doc: Record<string, any> | null): LoginKey {
  if (!doc) throw new Error('The server did not answer with the saved record.')
  const key = Object.fromEntries(KEY_FIELDS.map((field) => [field, doc[field] ?? null])) as unknown as LoginKey
  const others = records.keys.filter((row) => row.name !== key.name)
  records.keys = [...others, key].sort((first, second) => first.name.localeCompare(second.name))
  return key
}

export async function saveKey(name: string, values: Partial<LoginKey>): Promise<LoginKey> {
  return keepKey(await setValue.submit({ doctype: KEY, name, fieldname: values }))
}

export async function insertKey(doc: Partial<LoginKey> & Record<string, any>): Promise<LoginKey> {
  return keepKey(await insertDoc.submit({ doc: { ...doc, doctype: KEY } }))
}

export async function removeKey(name: string) {
  await deleteDoc.submit({ doctype: KEY, name })
  records.keys = records.keys.filter((key) => key.name !== name)
}

export const CUSTOM_FIELDS = ['authorize_url', 'access_token_url', 'api_endpoint', 'api_endpoint_args', 'auth_url_data', 'user_id_property', 'custom_base_url']

/** A Custom provider's addresses and settings, for its page (the secret is never read). */
export function getKeyDetails(name: string) {
  return keyDetails.submit({ doctype: KEY, fieldname: [...KEY_FIELDS.filter((field) => field !== 'client_secret'), ...CUSTOM_FIELDS], filters: { name } })
}

export async function getProviderDefaults(kind: string): Promise<Record<string, any>> {
  const answer = await providerDefaults.submit({ docs: { doctype: KEY, __islocal: 1 }, method: 'get_social_login_provider', args: { provider: kind } })
  // run_doc_method also answers the unsaved record in `docs`, and api.ts hands back the whole body when it has docs
  return (answer as { message?: Record<string, any> } | null)?.message ?? answer ?? {}
}

/** The Calendars and apps Google secret, copied into the sign-in record on save and never shown. */
export function getGoogleSecret() {
  return password.submit({ doctype: GOOGLE, name: GOOGLE, fieldname: 'client_secret' })
}
