// The sign-in providers Settings › Sign-in offers: every kind in Frappe's Social Login Key except "Frappe" (owner,
// 12 Dec 2026). A named provider has one record with a fixed name, because Frappe's callback looks it up by that name
// (frappe/integrations/oauth2_logins.py); a Custom provider is named from its button label (`autoname` scrubs it).
// docs/login-override/SIGN-IN-API.md §1.2 and §1.3.

export type ProviderKind = 'Google' | 'Office 365' | 'GitHub' | 'Facebook' | 'Salesforce' | 'Keycloak' | 'fairlogin' | 'Custom'

export interface ProviderInfo {
  kind: ProviderKind
  /** The record name Frappe's callback reads; '' for Custom (scrubbed from the label). */
  name: string
  /** Where the provider explains how to make the keys (checked 12 Dec 2026). */
  guide: string
  /** The admin types the base address (Keycloak), or may change a filled one (fairlogin). */
  baseUrl: 'none' | 'typed' | 'filled'
  /** The button may carry another label (Keycloak). */
  relabel?: boolean
}

export const PROVIDERS: ProviderInfo[] = [
  { kind: 'Google', name: 'google', guide: 'https://developers.google.com/identity/protocols/oauth2/web-server#creatingcred', baseUrl: 'none' },
  { kind: 'Office 365', name: 'office_365', guide: 'https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app', baseUrl: 'none' },
  { kind: 'GitHub', name: 'github', guide: 'https://docs.github.com/en/apps/oauth-apps/building-oauth-apps/creating-an-oauth-app', baseUrl: 'none' },
  { kind: 'Facebook', name: 'facebook', guide: 'https://developers.facebook.com/docs/facebook-login/web', baseUrl: 'none' },
  {
    kind: 'Salesforce',
    name: 'salesforce',
    guide: 'https://help.salesforce.com/s/articleView?id=sf.connected_app_create_basics.htm&type=5',
    baseUrl: 'none',
  },
  { kind: 'Keycloak', name: 'keycloak', guide: 'https://www.keycloak.org/docs/latest/server_admin/#_oidc_clients', baseUrl: 'typed', relabel: true },
  { kind: 'fairlogin', name: 'fairlogin', guide: 'https://www.fairkom.eu/en/fairlogin', baseUrl: 'filled' },
  { kind: 'Custom', name: '', guide: '', baseUrl: 'typed' },
]

export const NAMED_PROVIDERS = PROVIDERS.filter((provider) => provider.kind !== 'Custom')

export function providerInfo(kind: string | null | undefined): ProviderInfo | undefined {
  return PROVIDERS.find((provider) => provider.kind === kind)
}

/** Frappe's `frappe.scrub`: spaces and hyphens to underscores, lower case. */
export function scrub(text: string): string {
  return text.replace(/[ -]/g, '_').toLowerCase()
}

/** Frappe's callback path for a Custom provider (its `redirect_url`). */
export function customRedirectPath(label: string): string {
  return '/api/method/frappe.integrations.oauth2_logins.custom/' + scrub(label.trim())
}

/** The address to register at the provider: this site followed by the record's `redirect_url`. */
export function redirectAddress(path: string | null | undefined): string {
  if (!path) return ''
  return /^https?:\/\//.test(path) ? path : window.location.origin + path
}

/** Frappe's own icon files for the named providers (set_icon). */
const ICONS: Partial<Record<ProviderKind, string>> = {
  Google: 'google.svg',
  'Office 365': 'office_365.svg',
  GitHub: 'github.svg',
  Facebook: 'facebook.svg',
  Salesforce: 'salesforce.svg',
  fairlogin: 'fair.svg',
}

export function providerIcon(kind: ProviderKind): string {
  const file = ICONS[kind]
  return file ? '/assets/frappe/icons/social/' + file : ''
}
