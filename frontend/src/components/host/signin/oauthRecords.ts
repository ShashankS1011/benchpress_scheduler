// Frappe's own records behind Settings › Sign-in for other apps (SIGN-IN-API.md §4): OAuth Client (this site signs
// people in to another app) and OAuth Settings `enable_dynamic_client_registration`. System Manager only. The client
// secret is never read back: Frappe answers it in clear on a full GET, so the list and the app page ask only for the
// fields they show (frappe.client.get_value), and the secret is shown once, from what the browser made and sent.
import { createListResource, createResource } from 'frappe-ui'
import { __ } from '@/i18n'

const CLIENT = 'OAuth Client'
const SETTINGS = 'OAuth Settings'
const SELF_REGISTRATION = 'enable_dynamic_client_registration'
export const SCHEDULER_ROLES = ['Scheduler Host', 'Scheduler Admin', 'System Manager']

export interface OAuthApp {
  name: string
  app_name: string
  default_redirect_uri?: string | null
  /** Guest: the app registered itself (frappe.integrations.oauth2.register_client saves it signed out). */
  owner?: string | null
}

export interface OAuthAppDetails extends OAuthApp {
  redirect_uris?: string | null
  scopes?: string | null
  grant_type?: string | null
  response_type?: string | null
  skip_authorization?: number | null
  roles: string[]
}

export const appList = createListResource<OAuthApp>({
  doctype: CLIENT,
  fields: ['name', 'app_name', 'default_redirect_uri', 'owner'],
  orderBy: 'creation desc',
  pageLength: 200,
})
const selfRegistration = createResource<number | null>({ url: 'frappe.client.get_single_value', method: 'GET' })
const appValues = createResource<Record<string, any>>({ url: 'frappe.client.get_value', method: 'GET' })
const appRoles = createResource<{ role: string }[]>({ url: 'frappe.client.get_list', method: 'GET' })
const setValue = createResource<Record<string, any>>({ url: 'frappe.client.set_value' })
const insertDoc = createResource<Record<string, any>>({ url: 'frappe.client.insert' })
const deleteDoc = createResource({ url: 'frappe.client.delete' })

export async function getSelfRegistration(): Promise<boolean> {
  return !!Number(await selfRegistration.submit({ doctype: SETTINGS, field: SELF_REGISTRATION }))
}

export async function saveSelfRegistration(on: boolean) {
  await setValue.submit({ doctype: SETTINGS, name: SETTINGS, fieldname: { [SELF_REGISTRATION]: on ? 1 : 0 } })
}

export async function getApp(name: string): Promise<OAuthAppDetails | null> {
  const [doc, roles] = await Promise.all([
    appValues.submit({
      doctype: CLIENT,
      fieldname: ['name', 'app_name', 'default_redirect_uri', 'owner', 'redirect_uris', 'scopes', 'grant_type', 'response_type', 'skip_authorization'],
      filters: { name },
    }),
    appRoles.submit({ doctype: 'OAuth Client Role', parent: CLIENT, fields: ['role'], filters: { parent: name, parenttype: CLIENT }, limit_page_length: 50 }),
  ])
  if (!doc?.name) return null
  return { ...doc, roles: (roles || []).map((row) => row.role) } as OAuthAppDetails
}

export function insertApp(doc: Record<string, any>) {
  return insertDoc.submit({ doc: { ...doc, doctype: CLIENT } })
}

export function saveApp(name: string, values: Record<string, any>) {
  return setValue.submit({ doctype: CLIENT, name, fieldname: values })
}

export function deleteApp(name: string) {
  return deleteDoc.submit({ doctype: CLIENT, name })
}

/** A 32-character secret made in the browser (Frappe's own is 10 characters). */
export function newSecret(length = 32): string {
  const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
  const bytes = crypto.getRandomValues(new Uint8Array(length * 2))
  let out = ''
  for (const byte of bytes) {
    if (byte >= 256 - (256 % alphabet.length)) continue
    out += alphabet[byte % alphabet.length]
    if (out.length === length) break
  }
  return out.length === length ? out : out + newSecret(length - out.length)
}

/** The addresses an app developer asks for (frappe/integrations/oauth2.py ENDPOINTS), on this site. */
export function developerAddresses(origin = window.location.origin) {
  return [
    { key: 'authorize', label: __('Authorize'), value: origin + '/api/method/frappe.integrations.oauth2.authorize' },
    { key: 'token', label: __('Token'), value: origin + '/api/method/frappe.integrations.oauth2.get_token' },
    { key: 'userinfo', label: __('User info'), value: origin + '/api/method/frappe.integrations.oauth2.openid_profile' },
    { key: 'openid', label: __('OpenID configuration'), value: origin + '/.well-known/openid-configuration' },
  ]
}
