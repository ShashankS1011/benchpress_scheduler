// Boot object written into the page by the www controllers (window.sched_boot, plan 40 §3.1).
// Host shell (/scheduler): {kind:'host', user, full_name, roles, is_admin, host, branding, settings, demo_mode,
// demo_allowed, site_name, show_powered_by}. Guest shell (/book): {kind:'guest', branding (public subset),
// privacy_url, consent_text, show_powered_by, week_start, time_format, embed}. Auth shell carries
// show_powered_by too. Missing show_powered_by means on (the default). No secret or other person's data is ever in it.

export interface Branding {
  organisation_name: string
  short_name: string
  logo: string
  logo_dark: string
  favicon: string
  primary_color: string
  accent_color: string
}

export interface HostProfile {
  /** The Scheduler Host name. */
  name?: string
  slug: string
  display_name: string
  timezone: string
  time_format: string
}

/** A social login the sign-in page offers (www/login.py through auth_pages.py): text and an address, never HTML. */
export interface AuthProvider {
  name: string
  label: string
  url: string
  /** An image URL on this site or https, '' when none. */
  icon: string
}

/** Auth shell only (kind 'auth': /login, /update-password, /welcome; app/benchpress_scheduler/auth_pages.py). */
export interface AuthBoot {
  // /login, from Frappe's own login context
  signup?: boolean
  password_login?: boolean
  providers?: AuthProvider[]
  ldap_method?: string
  email_link?: boolean
  login_kinds?: string[]
  /** redirect-to as a path on this site, '' when absent or pointing elsewhere. */
  redirect_to?: string
  // /update-password
  signed_in?: boolean
  password_policy?: boolean
  // /update-password and /welcome
  email?: string
  full_name?: string
}

export interface SchedBoot {
  kind: 'host' | 'guest' | 'auth'
  user: string
  full_name: string
  roles: string[]
  is_admin: boolean
  host: HostProfile | null
  /** The user's picture (User.user_image), '' when none. */
  image?: string
  branding: Branding
  settings: { week_start: string; time_format: string; default_timezone: string }
  demo_mode: boolean
  demo_allowed: boolean
  site_name?: string
  /** The site language (System Settings `language`), e.g. 'en' or 'ar'. Both shells; additive key, T-24
   *  (41-api-changes.md item 4). UiProvider uses it for Reka's locale and reading direction; '' or missing = 'en'. */
  lang?: string
  /** Scheduler Settings "show_powered_by": the "Powered by" credit (ProductCredit.vue). All shells; on by
   *  default, so only an explicit false hides the credit. */
  show_powered_by?: boolean
  // guest shell only
  privacy_url?: string
  consent_text?: string
  week_start?: string
  time_format?: string
  embed?: boolean
  // auth shell only (login-agent)
  page?: 'login' | 'update-password' | 'welcome'
  auth?: AuthBoot
}

const emptyBranding: Branding = {
  organisation_name: '',
  short_name: '',
  logo: '',
  logo_dark: '',
  favicon: '',
  primary_color: '',
  accent_color: '',
}

const empty: SchedBoot = {
  kind: 'host',
  user: 'Guest',
  full_name: '',
  roles: [],
  is_admin: false,
  host: null,
  branding: emptyBranding,
  settings: { week_start: 'Monday', time_format: '12 h', default_timezone: 'UTC' },
  demo_mode: false,
  demo_allowed: false,
}

const raw = (window.sched_boot || {}) as Partial<SchedBoot>
export const boot: SchedBoot = {
  ...empty,
  ...raw,
  kind: raw.kind === 'guest' || raw.kind === 'auth' ? raw.kind : 'host',
  lang: typeof raw.lang === 'string' && raw.lang ? raw.lang : 'en',
  roles: Array.isArray(raw.roles) ? raw.roles : [],
  host: raw.host || null,
  settings: { ...empty.settings, ...(raw.settings || {}) },
  branding: { ...emptyBranding, ...(raw.branding || {}) },
}
