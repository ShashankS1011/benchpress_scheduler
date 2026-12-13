// @vitest-environment jsdom
// The lock-out guard on the screen (design.md §2.2), the sign-in sentence (§5.2), the Ways in rows and the provider
// helpers: pure functions, so every refusal and every count is pinned here.
import { describe, expect, it, vi } from 'vitest'

vi.mock('frappe-ui', () => ({ createListResource: () => ({}), createResource: () => ({}) }))
import { applyChange, isShown, judge, onlyWay, waysIn, type LoginKey, type WaysState } from '../guard'
import { signInSentence } from '../sentence'
import { wayRows } from '../rows'
import { customRedirectPath, NAMED_PROVIDERS, scrub } from '../providers'
import { newSecret, developerAddresses } from '../oauthRecords'

const google: LoginKey = { name: 'google', social_login_provider: 'Google', provider_name: 'Google', enable_social_login: 1, client_id: 'g-id', base_url: 'https://www.googleapis.com', client_secret: '*****', icon: '/assets/frappe/icons/social/google.svg' }
const keycloak: LoginKey = { name: 'keycloak', social_login_provider: 'Keycloak', provider_name: 'Company account', enable_social_login: 1, client_id: 'k', base_url: 'https://sso.example.com/realms/acme', client_secret: '****', sign_ups: 'Allow' }
const state = (over: Partial<WaysState> = {}): WaysState => ({ password: true, emailLink: false, ldap: false, keys: [], ...over })

describe('what counts as a way in', () => {
  it('a provider counts only when the sign-in page shows it: on, client ID, base address and a stored secret', () => {
    expect(isShown(google)).toBe(true)
    expect(isShown({ ...google, enable_social_login: 0 })).toBe(false)
    expect(isShown({ ...google, client_secret: '' })).toBe(false)
    expect(isShown({ ...google, base_url: '' })).toBe(false)
    expect(isShown({ ...google, client_id: null })).toBe(false)
    expect(waysIn(state({ emailLink: true, ldap: true, keys: [google, { ...keycloak, client_secret: '' }] })).map((way) => way.key)).toEqual([
      'password',
      'email_link',
      'ldap',
      'provider:google',
    ])
  })

  it('marks the only way in, and none while there are more', () => {
    expect(onlyWay(state())).toBe('password')
    expect(onlyWay(state({ password: false, keys: [google] }))).toBe('provider:google')
    expect(onlyWay(state({ keys: [google] }))).toBeNull()
  })
})

describe('the guard', () => {
  it('refuses turning off the last way, whichever it is', () => {
    expect(judge(state(), { kind: 'password', on: false })).toEqual({ verdict: 'refuse', way: 'Password sign-in' })
    expect(judge(state({ password: false, emailLink: true }), { kind: 'email_link', on: false })).toEqual({ verdict: 'refuse', way: 'Sign-in link by email' })
    const onlyGoogle = state({ password: false, keys: [google] })
    expect(judge(onlyGoogle, { kind: 'provider', name: 'google', values: { enable_social_login: 0 } })).toEqual({ verdict: 'refuse', way: 'Google' })
    expect(judge(onlyGoogle, { kind: 'remove', name: 'google' })).toEqual({ verdict: 'refuse', way: 'Google' })
    expect(judge(onlyGoogle, { kind: 'provider', name: 'google', values: { base_url: '' } })).toEqual({ verdict: 'refuse', way: 'Google' })
  })

  it('LDAP on keeps a way in, so nothing is refused', () => {
    expect(judge(state({ ldap: true }), { kind: 'password', on: false }).verdict).toBe('confirm')
  })

  it('asks before password goes off while other ways stay, and names them', () => {
    expect(judge(state({ keys: [google, keycloak] }), { kind: 'password', on: false })).toEqual({ verdict: 'confirm', ways: ['Google', 'Company account'] })
  })

  it('saves anything else, including turning a way on', () => {
    expect(judge(state({ keys: [google] }), { kind: 'remove', name: 'google' }).verdict).toBe('save')
    expect(judge(state({ password: false, keys: [google] }), { kind: 'email_link', on: true }).verdict).toBe('save')
    expect(judge(state(), { kind: 'email_link', on: true }).verdict).toBe('save')
  })

  it('applies a change without touching the state it was given', () => {
    const before = state({ keys: [google] })
    const after = applyChange(before, { kind: 'provider', name: 'google', values: { enable_social_login: 0 } })
    expect(after.keys[0].enable_social_login).toBe(0)
    expect(before.keys[0].enable_social_login).toBe(1)
  })
})

describe('the sign-in sentence', () => {
  it('says what a visitor sees, providers A to Z, and whether new people can join', () => {
    expect(signInSentence(state({ keys: [google, keycloak] }), false)).toBe(
      'The sign-in page shows email and password, Continue with Company account, and Continue with Google. New people cannot create an account: they join by invite.',
    )
    expect(signInSentence(state({ password: false, emailLink: true }), true)).toBe('The sign-in page shows a sign-in link by email. New people can create an account.')
    expect(signInSentence(state({ keys: [{ ...google, client_secret: '' }] }), false)).toContain('shows email and password.')
  })
})

describe('the Ways in rows', () => {
  const input = (over: Partial<WaysState> = {}, googleClientId = '') => ({ state: state(over), signup: false, googleClientId })

  it('built-in ways first, then providers by the name on the button; the details say what is missing', () => {
    const rows = wayRows(input({ keys: [google, keycloak, { ...keycloak, name: 'acme', social_login_provider: 'Custom', provider_name: 'Acme SSO', client_secret: '' }] }, 'g-id'))
    expect(rows.map((row) => row.label)).toEqual(['Password sign-in', 'Sign-in link by email', 'Acme SSO', 'Company account', 'Google'])
    const [, , acme, company, googleRow] = rows
    expect(acme.needsKeys).toBe(true)
    expect(acme.badge?.label).toBe('No keys yet')
    expect(company.detail).toBe('Keycloak, keys saved')
    expect(company.newPeople).toBe('Allowed')
    expect(googleRow.detail).toBe('Google, same keys as Calendars and apps')
    expect(googleRow.newPeople).toBe('Main switch (off)')
    expect(rows[0].newPeople).toBe('')
  })

  it('a missing base address says the button does not show', () => {
    const [, , row] = wayRows(input({ keys: [{ ...keycloak, base_url: '' }] }))
    expect(row.badge?.label).toBe('Not shown: base address missing')
  })

  it('Google keys in Calendars and apps and no Google record: a ready row, off', () => {
    const rows = wayRows(input({}, 'g-id'))
    const ready = rows.find((row) => row.ready)
    expect(ready?.label).toBe('Google')
    expect(ready?.on).toBe(false)
    expect(ready?.badge?.label).toBe('Ready: the keys from Calendars and apps')
    expect(wayRows(input({ keys: [google] }, 'g-id')).some((row) => row.ready)).toBe(false)
  })

  it('a provider made elsewhere as "Frappe" is never named so and never edited here', () => {
    const [, , row] = wayRows(input({ keys: [{ ...google, name: 'frappe', social_login_provider: 'Frappe', provider_name: 'Frappe' }] }))
    expect(row.label).toBe('Another site')
    expect(row.editable).toBe(false)
  })
})

describe('providers', () => {
  it('offers every named kind but Frappe, with the record names Frappe callbacks read', () => {
    expect(NAMED_PROVIDERS.map((provider) => provider.kind)).toEqual(['Google', 'Office 365', 'GitHub', 'Facebook', 'Salesforce', 'Keycloak', 'fairlogin'])
    expect(NAMED_PROVIDERS.find((provider) => provider.kind === 'Office 365')?.name).toBe('office_365')
  })

  it("fills a Custom provider's callback address from its label, as Frappe names the record", () => {
    expect(scrub('Company SSO')).toBe('company_sso')
    expect(scrub('Acme-ID Login')).toBe('acme_id_login')
    expect(customRedirectPath(' Company SSO ')).toBe('/api/method/frappe.integrations.oauth2_logins.custom/company_sso')
  })
})

describe('OAuth helpers', () => {
  it('makes a 32-character secret from the browser', () => {
    const secret = newSecret()
    expect(secret).toMatch(/^[A-Za-z2-9]{32}$/)
    expect(newSecret()).not.toBe(secret)
  })

  it("lists the four developer addresses on this site", () => {
    expect(developerAddresses('https://book.example.com').map((address) => address.value)).toEqual([
      'https://book.example.com/api/method/frappe.integrations.oauth2.authorize',
      'https://book.example.com/api/method/frappe.integrations.oauth2.get_token',
      'https://book.example.com/api/method/frappe.integrations.oauth2.openid_profile',
      'https://book.example.com/.well-known/openid-configuration',
    ])
  })
})
