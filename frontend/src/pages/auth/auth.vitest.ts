// @vitest-environment jsdom
// The sign-in pages (pages/auth): the views and their words, field errors tied to their fields, busy states, the
// closed sign-up, the set-password page and the calm page for an account without a Scheduler role.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'

const bootState = vi.hoisted(() => ({
  boot: {
    kind: 'auth',
    page: 'login',
    user: 'Guest',
    lang: 'en',
    show_powered_by: true,
    branding: { organisation_name: 'Acme Clinic', short_name: '', logo: '', logo_dark: '', favicon: '', primary_color: '#104CF8', accent_color: '' },
    auth: {} as Record<string, any>,
  } as Record<string, any>,
}))
vi.mock('@/boot', () => bootState)
const call = vi.hoisted(() => vi.fn())
const assign = vi.hoisted(() => vi.fn())
vi.mock('@/lib/auth', async (orig) => ({ ...(await orig<typeof import('@/lib/auth')>()), frappeCall: call, go: assign }))

import SignIn from './SignIn.vue'
import SetPassword from './SetPassword.vue'
import AccountReady from './AccountReady.vue'
import AuthPage from './AuthPage.vue'

let wrapper: VueWrapper | null = null
function show(component: any) {
  wrapper = mount(component, { attachTo: document.body })
  return wrapper
}
const field = (w: VueWrapper, testid: string) => w.get(`[data-testid=${testid}]`).element as HTMLInputElement
const errorOf = (input: HTMLInputElement) =>
  (input.getAttribute('aria-describedby') || '')
    .split(' ')
    .map((id) => document.getElementById(id)?.textContent || '')
    .join(' ')

beforeEach(() => {
  call.mockReset()
  assign.mockReset()
  bootState.boot.page = 'login'
  bootState.boot.user = 'Guest'
  bootState.boot.auth = { signup: true, password_login: true, providers: [], email_link: false, login_kinds: ['email'], redirect_to: '' }
  window.history.replaceState(null, '', '/login')
})
afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  vi.restoreAllMocks()
})

describe('sign in', () => {
  it('says what to fill in, on the field, and focuses the first wrong one', async () => {
    const w = show(SignIn)
    expect(w.get('h1').text()).toBe('Sign in')
    expect(w.text()).toContain('to Acme Clinic')
    expect(field(w, 'login-email').getAttribute('autocomplete')).toBe('username')
    expect(field(w, 'login-password').getAttribute('autocomplete')).toBe('current-password')
    await w.get('[data-testid=login-form]').trigger('submit')
    await flushPromises()
    expect(call).not.toHaveBeenCalled()
    expect(field(w, 'login-email').getAttribute('aria-invalid')).toBe('true')
    expect(errorOf(field(w, 'login-email'))).toContain('Enter your email.')
    expect(errorOf(field(w, 'login-password'))).toContain('Enter your password.')
    expect(document.activeElement).toBe(field(w, 'login-email'))
    await w.get('[data-testid=login-email]').setValue('nobody')
    await w.get('[data-testid=login-form]').trigger('submit')
    await flushPromises()
    expect(errorOf(field(w, 'login-email'))).toContain('Enter an email like name@company.com.')
  })

  it('the Administrator signs in by name: Frappe finds users by name, and that name is not an email', async () => {
    call.mockResolvedValueOnce({ status: 200, json: { message: 'Logged In', home_page: '/app' } })
    const w = show(SignIn)
    await w.get('[data-testid=login-email]').setValue(' administrator ')
    await w.get('[data-testid=login-password]').setValue('right')
    await w.get('[data-testid=login-form]').trigger('submit')
    await flushPromises()
    expect(call).toHaveBeenCalledWith('login', { usr: 'administrator', pwd: 'right' })
    expect(w.get('h1').text()).toBe('Signed in')
  })

  it('a wrong password: one alert, the password text selected; the button is busy while it waits', async () => {
    let answer: (v: unknown) => void = () => {}
    call.mockReturnValueOnce(new Promise((r) => (answer = r)))
    const w = show(SignIn)
    await w.get('[data-testid=login-email]').setValue('tom@example.com')
    await w.get('[data-testid=login-password]').setValue('wrong')
    await w.get('[data-testid=login-form]').trigger('submit')
    await flushPromises()
    const button = w.get('[data-testid=login-submit]')
    expect(button.attributes('aria-busy')).toBe('true')
    expect(button.text()).toContain('Signing in')
    expect(field(w, 'login-email').readOnly).toBe(true)
    answer({ status: 401, json: { message: 'Invalid Login Credentials' } })
    await flushPromises()
    expect(call).toHaveBeenCalledWith('login', { usr: 'tom@example.com', pwd: 'wrong' })
    expect(w.get('[data-testid=login-alert]').text()).toBe('The email or password is not correct.')
    expect(w.get('[data-testid=login-alert]').attributes('role')).toBe('alert')
    const pw = field(w, 'login-password')
    expect([pw.selectionStart, pw.selectionEnd]).toEqual([0, 5])
    expect(button.attributes('aria-busy')).toBeUndefined()
  })

  it('a good password opens redirect-to, after the "Signed in" state', async () => {
    bootState.boot.auth.redirect_to = '/scheduler/bookings'
    call.mockResolvedValueOnce({ status: 200, json: { message: 'No App', home_page: '/scheduler' } })
    const w = show(SignIn)
    await w.get('[data-testid=login-email]').setValue('tom@example.com')
    await w.get('[data-testid=login-password]').setValue('right')
    await w.get('[data-testid=login-form]').trigger('submit')
    await flushPromises()
    expect(w.get('h1').text()).toBe('Signed in')
    expect(document.activeElement).toBe(w.get('h1').element)
    expect(assign).toHaveBeenCalledWith('/scheduler/bookings')
  })

  it('Show and Hide the password', async () => {
    const w = show(SignIn)
    const reveal = w.get('[data-testid=login-password-reveal]')
    expect(reveal.attributes('aria-pressed')).toBe('false')
    await reveal.trigger('click')
    expect(field(w, 'login-password').type).toBe('text')
    expect(reveal.attributes('aria-pressed')).toBe('true')
    expect(reveal.text()).toBe('Hide')
  })

  it('with sign-up off: the invite line and the closed state; never an admin name', async () => {
    bootState.boot.auth.signup = false
    let w = show(SignIn)
    expect(w.text()).toContain('No account yet? Ask a Scheduler admin in your workspace for an invite.')
    expect(w.find('[data-testid=login-to-signup]').exists()).toBe(false)
    w.unmount()
    window.history.replaceState(null, '', '/login#signup')
    w = show(SignIn)
    expect(w.get('h1').text()).toBe('Create your account')
    expect(w.get('[data-testid=signup-closed]').text()).toContain('Sign-up is closed on this workspace.')
    expect(w.find('[data-testid=signup-form]').exists()).toBe(false)
  })
})

describe('create an account and reset the password', () => {
  it('signs up with Frappe and says to check the email; an existing email is told on its field', async () => {
    window.history.replaceState(null, '', '/login#signup')
    call.mockResolvedValueOnce({ status: 200, json: { message: [0, 'Already Registered'] } })
    const w = show(SignIn)
    expect(field(w, 'signup-name').getAttribute('autocomplete')).toBe('name')
    expect(field(w, 'signup-email').getAttribute('autocomplete')).toBe('email')
    await w.get('[data-testid=signup-name]').setValue('Nina Park')
    await w.get('[data-testid=signup-email]').setValue('nina@example.com')
    await w.get('[data-testid=signup-form]').trigger('submit')
    await flushPromises()
    expect(call).toHaveBeenCalledWith('frappe.core.doctype.user.user.sign_up', { email: 'nina@example.com', full_name: 'Nina Park', redirect_to: '' })
    expect(errorOf(field(w, 'signup-email'))).toContain('This email already has an account. Sign in, or reset your password.')
    call.mockResolvedValueOnce({ status: 200, json: { message: [1, 'x'] } })
    await w.get('[data-testid=signup-email]').setValue('nina.new@example.com')
    await w.get('[data-testid=signup-form]').trigger('submit')
    await flushPromises()
    expect(w.get('[data-testid=auth-done]').text()).toBe('Check your email. We sent you a link to set your password.')
    expect(document.activeElement).toBe(w.get('[data-testid=auth-done]').element)
  })

  it('a closed sign-up found on submit shows the closed state', async () => {
    window.history.replaceState(null, '', '/login#signup')
    call.mockResolvedValueOnce({ status: 417, json: { _server_messages: JSON.stringify([JSON.stringify({ message: 'Sign Up is disabled' })]) } })
    const w = show(SignIn)
    await w.get('[data-testid=signup-name]').setValue('Nina Park')
    await w.get('[data-testid=signup-email]').setValue('nina@example.com')
    await w.get('[data-testid=signup-form]').trigger('submit')
    await flushPromises()
    expect(w.find('[data-testid=signup-closed]').exists()).toBe(true)
  })

  it('reset: one answer for every email, and its own words for 429', async () => {
    window.history.replaceState(null, '', '/login#forgot')
    call.mockResolvedValueOnce({ status: 429, json: {} })
    const w = show(SignIn)
    expect(w.get('h1').text()).toBe('Reset your password')
    await w.get('[data-testid=forgot-email]').setValue('who@example.com')
    await w.get('[data-testid=forgot-form]').trigger('submit')
    await flushPromises()
    expect(w.get('[data-testid=forgot-alert]').text()).toBe('Too many tries. Try again in an hour.')
    call.mockResolvedValueOnce({ status: 200, json: {} })
    await w.get('[data-testid=forgot-form]').trigger('submit')
    await flushPromises()
    expect(call).toHaveBeenLastCalledWith('frappe.core.doctype.user.user.reset_password', { user: 'who@example.com' })
    expect(w.get('[data-testid=auth-done]').text()).toBe('If this email has an account, a reset link is on its way. Check your inbox.')
  })

  it('moving to another view moves focus to its heading', async () => {
    const w = show(SignIn)
    window.history.replaceState(null, '', '/login#forgot')
    window.dispatchEvent(new HashChangeEvent('hashchange'))
    await flushPromises()
    expect(w.get('h1').text()).toBe('Reset your password')
    expect(document.activeElement).toBe(w.get('h1').element)
  })
})

describe('other sign-in ways, only when Frappe has them on', () => {
  it('social logins as text buttons, the email link, and no password form when it is off', async () => {
    bootState.boot.auth = {
      ...bootState.boot.auth,
      password_login: false,
      email_link: true,
      providers: [{ name: 'google', label: 'Google', url: 'https://accounts.example.com/o', icon: '' }],
    }
    const w = show(SignIn)
    expect(w.find('[data-testid=login-form]').exists()).toBe(false)
    expect(w.get('[data-testid=provider-google]').attributes('href')).toBe('https://accounts.example.com/o')
    expect(w.get('[data-testid=provider-google]').text()).toBe('Continue with Google')
    expect(w.get('[data-testid=login-email-link]').attributes('href')).toBe('#login-with-email-link')
  })

  // design.md §6 (owner, 12 Dec 2026): 1 to 3 providers full width; from 4 on, two columns with the name only and the
  // email link as a text link; a name over 16 characters keeps one column. The server hands them over A to Z.
  const provider = (name: string, label: string, icon = '') => ({ name, label, url: `https://sso.example.com/${name}`, icon })
  const SIX = [
    provider('acme', 'Company SSO'),
    provider('github', 'GitHub', '/assets/frappe/icons/social/github.svg'),
    provider('google', 'Google', '/assets/frappe/icons/social/google.svg'),
    provider('keycloak', 'Keycloak'),
    provider('office_365', 'Office 365', '/assets/frappe/icons/social/office_365.svg'),
    provider('salesforce', 'Salesforce', '/assets/frappe/icons/social/salesforce.svg'),
  ]
  function withProviders(count: number, extra: Record<string, unknown> = {}) {
    bootState.boot.auth = { ...bootState.boot.auth, email_link: true, providers: SIX.slice(0, count), ...extra }
    return show(SignIn)
  }

  it('no provider: no "or" line, only the email link button', () => {
    const w = withProviders(0)
    expect(w.find('[data-testid=login-providers]').exists()).toBe(false)
    expect(w.get('[data-testid=login-email-link]').classes()).toContain('w-full')
  })

  for (const count of [1, 3]) {
    it(`${count} provider(s): one full-width "Continue with" button each, the email link a button`, () => {
      const w = withProviders(count)
      expect(w.get('[data-testid=login-providers]').attributes('data-layout')).toBe('stack')
      const buttons = w.findAll('[data-testid^=provider-]')
      expect(buttons).toHaveLength(count)
      expect(buttons.map((b) => b.text())).toEqual(SIX.slice(0, count).map((p) => `Continue with ${p.label}`))
      expect(w.get('[data-testid=login-email-link]').classes()).toContain('w-full')
    })
  }

  for (const count of [4, 6]) {
    it(`${count} providers: two columns, the name on the button, "Continue with" for assistive technology, the email link as text`, () => {
      const w = withProviders(count)
      const grid = w.get('[data-testid=login-providers]')
      expect(grid.attributes('data-layout')).toBe('grid')
      expect(grid.classes()).toContain('grid-cols-2')
      const buttons = w.findAll('[data-testid^=provider-]')
      expect(buttons.map((b) => b.text())).toEqual(SIX.slice(0, count).map((p) => p.label))
      expect(buttons.map((b) => b.attributes('aria-label'))).toEqual(SIX.slice(0, count).map((p) => `Continue with ${p.label}`))
      expect(w.get('[data-testid=login-email-link]').classes()).not.toContain('w-full')
      expect(w.get('[data-testid=login-email-link]').text()).toBe('Get a sign-in link by email')
    })
  }

  it('a name over 16 characters keeps every button in one column', () => {
    const w = withProviders(4, { providers: [...SIX.slice(0, 3), provider('long', 'Company single sign-on')] })
    expect(w.get('[data-testid=login-providers]').attributes('data-layout')).toBe('stack')
  })

  it("marks: the provider's image, GitHub's single-colour mark as an ink mask, a key without an image", () => {
    const w = withProviders(4)
    expect(w.get('[data-testid=provider-google] [data-mark]').attributes('data-mark')).toBe('image')
    expect(w.get('[data-testid=provider-github] [data-mark]').attributes('data-mark')).toBe('mask')
    expect(w.get('[data-testid=provider-keycloak] [data-mark]').attributes('data-mark')).toBe('key')
    expect(w.get('[data-testid=provider-acme] [data-mark]').attributes('data-mark')).toBe('key')
  })

  it('with password sign-in off the "or" line goes and the providers lead', () => {
    const w = withProviders(3, { password_login: false })
    expect(w.find('[data-testid=login-form]').exists()).toBe(false)
    expect(w.get('[data-testid=login-other]').text()).not.toMatch(/^or/)
  })

  it('the two-factor step', async () => {
    call.mockResolvedValueOnce({ status: 200, json: { verification: { method: 'OTP App', setup: true }, tmp_id: 'abc123' } })
    const w = show(SignIn)
    await w.get('[data-testid=login-email]').setValue('tom@example.com')
    await w.get('[data-testid=login-password]').setValue('right')
    await w.get('[data-testid=login-form]').trigger('submit')
    await flushPromises()
    expect(w.get('h1').text()).toBe('Enter your code')
    expect(field(w, 'otp-code').getAttribute('autocomplete')).toBe('one-time-code')
    call.mockResolvedValueOnce({ status: 200, json: { message: 'Logged In', home_page: '/scheduler' } })
    await w.get('[data-testid=otp-code]').setValue('123456')
    await w.get('[data-testid=otp-form]').trigger('submit')
    await flushPromises()
    expect(call).toHaveBeenLastCalledWith('login', { otp: '123456', tmp_id: 'abc123' })
    expect(assign).toHaveBeenCalledWith('/scheduler')
  })
})

describe('set a password', () => {
  beforeEach(() => {
    bootState.boot.page = 'update-password'
    bootState.boot.auth = { signed_in: false, password_policy: false, email: '' }
  })

  it('from an email link: two fields, they must match, then Frappe sets it and the page opens the home', async () => {
    window.history.replaceState(null, '', '/update-password?key=k1')
    const w = show(SetPassword)
    expect(w.get('h1').text()).toBe('Set your password')
    expect(w.find('[data-testid=pw-old]').exists()).toBe(false)
    expect(field(w, 'pw-new').getAttribute('autocomplete')).toBe('new-password')
    await w.get('[data-testid=pw-new]').setValue('correct horse 7')
    await w.get('[data-testid=pw-confirm]').setValue('correct horse 8')
    await w.get('[data-testid=set-password-form]').trigger('submit')
    await flushPromises()
    expect(call).not.toHaveBeenCalled()
    expect(errorOf(field(w, 'pw-confirm'))).toContain('The passwords do not match.')
    await w.get('[data-testid=pw-confirm]').setValue('correct horse 7')
    call.mockResolvedValueOnce({ status: 200, json: { message: '/scheduler' } })
    await w.get('[data-testid=set-password-form]').trigger('submit')
    await flushPromises()
    expect(call).toHaveBeenCalledWith('frappe.core.doctype.user.user.update_password', {
      key: 'k1',
      old_password: '',
      new_password: 'correct horse 7',
      logout_all_sessions: '1',
    })
    expect(assign).toHaveBeenCalledWith('/welcome?redirect-to=%2Fscheduler')
  })

  it('a used or expired link says so and offers a new one', async () => {
    window.history.replaceState(null, '', '/update-password?key=old')
    call.mockResolvedValueOnce({ status: 410, json: { message: 'The reset password link has been expired' } })
    const w = show(SetPassword)
    await w.get('[data-testid=pw-new]').setValue('correct horse 7')
    await w.get('[data-testid=pw-confirm]').setValue('correct horse 7')
    await w.get('[data-testid=set-password-form]').trigger('submit')
    await flushPromises()
    expect(w.get('h1').text()).toBe('This link no longer works')
    expect(w.get('[data-testid=set-password-new-link]').attributes('href')).toBe('/login#forgot')
  })

  it('signed in without a key: change the password, the current one is asked', () => {
    bootState.boot.auth.signed_in = true
    window.history.replaceState(null, '', '/update-password')
    const w = show(SetPassword)
    expect(w.get('h1').text()).toBe('Change your password')
    expect(field(w, 'pw-old').getAttribute('autocomplete')).toBe('current-password')
  })
})

describe('the account without a Scheduler role', () => {
  it('is a calm page that names no admin and checks again without leaving', async () => {
    bootState.boot.page = 'welcome'
    bootState.boot.user = 'nina@example.com'
    bootState.boot.auth = { email: 'nina@example.com' }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ type: 'basic', status: 200 }))
    const w = show(AccountReady)
    expect(w.get('h1').text()).toBe('Your account is ready')
    expect(w.text()).toContain('You are signed in as nina@example.com.')
    expect(w.text()).toContain('A Scheduler admin in your workspace gives it.')
    await w.get('[data-testid=account-ready-check]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid=account-ready-status]').text()).toContain('No access yet')
    expect(assign).not.toHaveBeenCalled()
    vi.unstubAllGlobals()
  })
})

describe('the shell', () => {
  it('form first, the art hidden from assistive tech, the footer', () => {
    const w = show(AuthPage)
    const order = [...document.body.querySelectorAll('main, [data-testid=auth-art]')].map((e) => e.tagName.toLowerCase())
    expect(order).toEqual(['main', 'aside'])
    expect(w.get('[data-testid=auth-art]').attributes('aria-hidden')).toBe('true')
    expect(w.text()).toContain('Powered by Benchpress Scheduler')
    expect(w.get('[data-testid=auth-book]').attributes('href')).toBe('/book')
    expect(w.get('[data-testid=auth-tenant]').text()).toContain('Acme Clinic')
    for (const word of ['Frappe', 'ERPNext', 'Selfmade', 'Ninja', 'Hallmark']) expect(w.html()).not.toContain(word)
  })
})
