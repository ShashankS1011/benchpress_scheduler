<script setup lang="ts">
// The sign-in page (/login): the views of landing/login.html, on the kit, talking to Frappe's own endpoints
// (lib/auth.ts). The hash picks the view, as on Frappe's own page: #login (default), #signup, #forgot and
// #login-with-email-link. Two more states come from answers: the two-factor code step and "Signed in".
// What is on comes from Frappe's login context (boot.auth, www/login.py): sign-up, the password form, social
// logins, LDAP and login with an email link. Each is shown only when it is on. With password sign-in off the "or"
// line goes and the providers lead.
// Forms check on submit, then a field again when it is left; the first wrong field takes focus; errors are tied
// to their field (UiForm / UiField). A changed view moves focus to its heading. While busy the button shows a
// spinner and its busy words and the inputs are read-only.
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { boot } from '@/boot'
import { __ } from '@/i18n'
import { UiButton, UiForm, UiInput, UiLink } from '@/components/ui'
import AuthAlert from '@/components/auth/AuthAlert.vue'
import AuthDone from '@/components/auth/AuthDone.vue'
import ProviderMark from '@/components/auth/ProviderMark.vue'
import PasswordField from '@/components/auth/PasswordField.vue'
import { orgName, pageTitleFor } from '@/stores/branding'
import {
  OFFLINE,
  UNREACHABLE,
  checkEmail,
  frappeCall,
  go,
  isOffline,
  loginErrorText,
  otpPrompt,
  signInTarget,
  signUpOutcome,
  type AuthReply,
} from '@/lib/auth'

type View = 'login' | 'signup' | 'forgot' | 'email-link' | 'otp' | 'ok'

const auth = boot.auth || {}
const signupOpen = ref(auth.signup === true)
const passwordLogin = auth.password_login !== false
const providers = auth.providers || []
// From four providers on, two columns with the name only and the email link as a text link (owner, 12 Dec 2026,
// design.md §6); a name over 16 characters on any button keeps them all in one column. The server sorts them A to Z.
const providerGrid = providers.length >= 4 && providers.every((provider) => provider.label.length <= 16)
const ldapMethod = auth.ldap_method || ''
const emailLink = auth.email_link === true
const kinds = auth.login_kinds?.length ? auth.login_kinds : ['email']
const emailOnly = kinds.length === 1 && kinds[0] === 'email'
const redirectTo = auth.redirect_to || ''

const idLabel = computed(() => {
  if (emailOnly) return __('Email')
  const user = kinds.includes('username')
  const mobile = kinds.includes('mobile')
  return user && mobile ? __('Email, username or mobile number') : user ? __('Email or username') : __('Email or mobile number')
})

function fromHash(): View {
  const h = window.location.hash.replace(/^#/, '')
  if (h === 'signup' || h === 'forgot') return h
  if (h === 'login-with-email-link' && emailLink) return 'email-link'
  return 'login'
}
const view = ref<View>(fromHash())
const heading = ref<HTMLElement | null>(null)

const TITLES: Record<View, () => string> = {
  login: () => __('Sign in'),
  signup: () => __('Create your account'),
  forgot: () => __('Reset your password'),
  'email-link': () => __('Get a sign-in link'),
  otp: () => __('Enter your code'),
  ok: () => __('Signed in'),
}
const title = computed(() => TITLES[view.value]())
watch(title, (t) => (document.title = pageTitleFor(t)), { immediate: true })

async function show(next: View) {
  view.value = next
  await nextTick()
  heading.value?.focus()
}
function onHash() {
  if (view.value === 'ok') return
  alerts.login = alerts.signup = alerts.forgot = alerts.link = alerts.otp = ''
  show(fromHash())
}
onMounted(() => window.addEventListener('hashchange', onHash))
onBeforeUnmount(() => window.removeEventListener('hashchange', onHash))

// -- state
const busy = ref<'' | 'login' | 'ldap' | 'signup' | 'forgot' | 'link' | 'otp'>('')
const alerts = reactive({ login: '', signup: '', forgot: '', link: '', otp: '' })
const login = reactive({ id: '', password: '' })
const signup = reactive({ name: '', email: '' })
const signupErrors = ref<Record<string, string>>({})
const signupDone = ref('')
const forgotEmail = ref('')
const forgotDone = ref(false)
const linkEmail = ref('')
const linkDone = ref(false)
const otp = reactive({ code: '', tmpId: '', prompt: '' })
const okText = ref('')
const pw = ref<InstanceType<typeof PasswordField> | null>(null)
const done = ref<InstanceType<typeof AuthDone> | null>(null)

// Frappe finds a user by name, and the Administrator's name is not an email: let that one name through.
const isAdministrator = (v: unknown) => String(v ?? '').trim().toLowerCase() === 'administrator'
const checkLoginId = (v: unknown) =>
  emailOnly && !isAdministrator(v)
    ? checkEmail(v, __('Enter your email.'))
    : String(v ?? '').trim()
      ? undefined
      : __('Enter your email.')
const checkName = (v: unknown) => (String(v ?? '').trim() ? undefined : __('Enter your full name.'))
const checkWorkEmail = (v: unknown) => checkEmail(v, __('Enter your work email.'))
const checkPlainEmail = (v: unknown) => checkEmail(v, __('Enter your email.'))
const checkCode = (v: unknown) => (String(v ?? '').trim() ? undefined : __('Enter the code.'))

async function focusDone() {
  await nextTick()
  done.value?.focus()
}

/** Run one call with the busy state, the offline check and the unreachable message. */
async function run(kind: NonNullable<typeof busy.value>, alert: keyof typeof alerts, call: () => Promise<void>) {
  alerts[alert] = ''
  if (isOffline()) {
    alerts[alert] = OFFLINE()
    return
  }
  busy.value = kind
  try {
    await call()
  } catch {
    alerts[alert] = UNREACHABLE()
  } finally {
    busy.value = ''
  }
}

// -- sign in: POST /api/method/login (or the LDAP method with the same fields)
function afterLogin(r: AuthReply, alert: 'login' | 'otp') {
  const m = r.json.message
  if (r.status === 200 && r.json.verification && m !== 'Logged In' && m !== 'No App') {
    otp.tmpId = String(r.json.tmp_id || '')
    otp.prompt = otpPrompt(r.json.verification)
    otp.code = ''
    show('otp')
  } else if (r.status === 200 && (m === 'Logged In' || m === 'No App')) {
    const to = signInTarget(r.json, redirectTo)
    okText.value = __('Opening your dashboard.')
    show('ok')
    go(to)
  } else if (r.status === 200 && m === 'Password Reset') {
    alerts[alert] = __('You need a new password. We sent you an email with a link to set it.')
  } else {
    alerts[alert] = loginErrorText(r.status, r.json)
    if (alert === 'login' && r.status !== 429) nextTick(() => pw.value?.select())
  }
}
function signIn() {
  return run('login', 'login', async () => afterLogin(await frappeCall('login', { usr: login.id.trim(), pwd: login.password }), 'login'))
}
function signInLdap() {
  if (!login.id.trim() || !login.password) {
    alerts.login = __('Enter your email and your password.')
    return
  }
  return run('ldap', 'login', async () => afterLogin(await frappeCall(ldapMethod, { usr: login.id.trim(), pwd: login.password }), 'login'))
}
function verifyCode() {
  return run('otp', 'otp', async () => afterLogin(await frappeCall('login', { otp: otp.code.trim(), tmp_id: otp.tmpId }), 'otp'))
}
function backToSignIn() {
  otp.code = ''
  alerts.otp = ''
  if (window.location.hash && window.location.hash !== '#login') window.location.hash = '#login'
  else show('login')
}

// -- create an account: frappe.core.doctype.user.user.sign_up
function createAccount() {
  signupErrors.value = {}
  return run('signup', 'signup', async () => {
    const r = await frappeCall('frappe.core.doctype.user.user.sign_up', {
      email: signup.email.trim(),
      full_name: signup.name.trim(),
      redirect_to: redirectTo,
    })
    const out = signUpOutcome(r)
    if (out.kind === 'done') {
      signupDone.value = out.text
      focusDone()
    } else if (out.kind === 'field') signupErrors.value = { email: out.text }
    else if (out.kind === 'closed') signupOpen.value = false
    else alerts.signup = out.text
  })
}

// -- reset password: frappe.core.doctype.user.user.reset_password. Frappe gives one answer for every email, so
// this page does too (no account probing); only 429 has its own words.
function sendReset() {
  return run('forgot', 'forgot', async () => {
    const r = await frappeCall('frappe.core.doctype.user.user.reset_password', { user: forgotEmail.value.trim() })
    if (r.status === 429) alerts.forgot = __('Too many tries. Try again in an hour.')
    else {
      forgotDone.value = true
      focusDone()
    }
  })
}

// -- login with an email link: frappe.www.login.send_login_link (only when Frappe has it on)
function sendLink() {
  return run('link', 'link', async () => {
    const r = await frappeCall('frappe.www.login.send_login_link', { email: linkEmail.value.trim(), redirect_to: redirectTo })
    if (r.status === 429) alerts.link = __('Too many tries. Try again in an hour.')
    else {
      linkDone.value = true
      focusDone()
    }
  })
}

// Opening "Reset your password" or the email link view takes the email already typed, as Frappe's page does.
watch(view, (v) => {
  const typed = login.id.trim()
  if (!typed || !/@/.test(typed)) return
  if (v === 'forgot' && !forgotEmail.value) forgotEmail.value = typed
  if (v === 'email-link' && !linkEmail.value) linkEmail.value = typed
})
</script>

<template>
  <section :key="view" class="auth-view" aria-labelledby="auth-h" :data-view="view" data-testid="auth-view">
    <h1 id="auth-h" ref="heading" tabindex="-1" class="text-2xl font-semibold text-ink outline-none focus-visible:rounded focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-focus">
      {{ title }}
    </h1>

    <!-- sign in -->
    <template v-if="view === 'login'">
      <p class="mt-2 text-ink-2">{{ __('to {0}', [orgName()]) }}</p>
      <UiForm v-if="passwordLogin" :summary="false" class="mt-10 grid gap-6" data-testid="login-form" @submit="signIn">
        <UiInput
          v-model="login.id"
          name="usr"
          :label="idLabel"
          required
          :required-message="__('Enter your email.')"
          :validate="checkLoginId"
          :inputmode="emailOnly ? 'email' : undefined"
          autocomplete="username"
          autocapitalize="none"
          spellcheck="false"
          size="touch"
          class="auth-48"
          :readonly="!!busy"
          data-testid="login-email"
        />
        <div class="grid gap-2">
          <PasswordField
            ref="pw"
            v-model="login.password"
            name="pwd"
            :label="__('Password')"
            autocomplete="current-password"
            :required-message="__('Enter your password.')"
            :readonly="!!busy"
            caps-hint
            data-testid="login-password"
          />
          <UiLink href="#forgot" standalone class="justify-self-end text-sm" data-testid="login-forgot">{{ __('Forgot password?') }}</UiLink>
        </div>
        <AuthAlert :text="alerts.login" data-testid="login-alert" />
        <div class="grid gap-3">
          <UiButton
            type="submit"
            variant="primary"
            size="touch"
            class="auth-48 w-full"
            :label="__('Sign in')"
            :loading="busy === 'login'"
            :loading-text="__('Signing in')"
            :disabled="!!busy && busy !== 'login'"
            data-testid="login-submit"
          />
          <UiButton
            v-if="ldapMethod"
            size="touch"
            class="auth-48 w-full"
            :label="__('Sign in with LDAP')"
            :loading="busy === 'ldap'"
            :loading-text="__('Signing in')"
            :disabled="!!busy && busy !== 'ldap'"
            data-testid="login-ldap"
            @click="signInLdap"
          />
        </div>
      </UiForm>

      <div v-if="providers.length || emailLink" class="mt-6 grid gap-3" data-testid="login-other">
        <p
          v-if="passwordLogin"
          class="flex items-center gap-4 text-sm text-ink-2 before:h-px before:flex-1 before:bg-line before:content-[''] after:h-px after:flex-1 after:bg-line after:content-['']"
        >
          {{ __('or') }}
        </p>
        <div v-if="providers.length" class="grid gap-3" :class="providerGrid ? 'grid-cols-2' : ''" :data-layout="providerGrid ? 'grid' : 'stack'" data-testid="login-providers">
          <UiButton
            v-for="p in providers"
            :key="p.name"
            :href="p.url"
            size="touch"
            class="auth-48 w-full min-w-0"
            :aria-label="providerGrid ? __('Continue with {0}', [p.label]) : undefined"
            :data-testid="'provider-' + p.name"
          >
            <ProviderMark :icon="p.icon" />
            <span class="truncate">{{ providerGrid ? p.label : __('Continue with {0}', [p.label]) }}</span>
          </UiButton>
        </div>
        <UiLink v-if="emailLink && providerGrid" href="#login-with-email-link" standalone class="justify-self-center text-sm" data-testid="login-email-link">
          {{ __('Get a sign-in link by email') }}
        </UiLink>
        <UiButton
          v-else-if="emailLink"
          href="#login-with-email-link"
          size="touch"
          class="auth-48 w-full"
          :label="__('Get a sign-in link by email')"
          data-testid="login-email-link"
        />
      </div>

      <p v-if="signupOpen" class="mt-10 text-ink-2" data-testid="login-to-signup">
        {{ __('New here?') }} <UiLink href="#signup">{{ __('Create an account') }}</UiLink>
      </p>
      <p v-else class="mt-10 text-ink-2" data-testid="login-no-signup">
        {{ __('No account yet? Ask a Scheduler admin in your workspace for an invite.') }}
      </p>
    </template>

    <!-- create an account -->
    <template v-else-if="view === 'signup'">
      <template v-if="signupOpen">
        <p class="mt-2 text-ink-2">{{ __('We email you a link to set your password.') }}</p>
        <UiForm v-if="!signupDone" :errors="signupErrors" :summary="false" class="mt-10 grid gap-6" data-testid="signup-form" @submit="createAccount">
          <UiInput
            v-model="signup.name"
            name="full_name"
            :label="__('Full name')"
            required
            :required-message="__('Enter your full name.')"
            :validate="checkName"
            autocomplete="name"
            maxlength="140"
            size="touch"
            class="auth-48"
            :readonly="!!busy"
            data-testid="signup-name"
          />
          <UiInput
            v-model="signup.email"
            name="email"
            :label="__('Work email')"
            required
            :required-message="__('Enter your work email.')"
            :validate="checkWorkEmail"
            inputmode="email"
            autocomplete="email"
            autocapitalize="none"
            spellcheck="false"
            maxlength="140"
            size="touch"
            class="auth-48"
            :readonly="!!busy"
            data-testid="signup-email"
          />
          <AuthAlert :text="alerts.signup" data-testid="signup-alert" />
          <UiButton
            type="submit"
            variant="primary"
            size="touch"
            class="auth-48 w-full"
            :label="__('Create account')"
            :loading="busy === 'signup'"
            :loading-text="__('Creating your account')"
            data-testid="signup-submit"
          />
        </UiForm>
        <AuthDone v-else ref="done" :text="signupDone" />
      </template>
      <div v-else class="mt-10 grid gap-3 rounded-surface border border-line bg-paper-2 p-6" data-testid="signup-closed">
        <p class="font-semibold text-ink">{{ __('Sign-up is closed on this workspace.') }}</p>
        <p class="text-ink-2">{{ __('Ask a Scheduler admin in your workspace for an invite. The invite email has a link to set your password.') }}</p>
      </div>
      <p class="mt-10 text-ink-2">
        {{ __('Have an account?') }} <UiLink href="#login" data-testid="signup-to-login">{{ __('Sign in') }}</UiLink>
      </p>
    </template>

    <!-- reset password -->
    <template v-else-if="view === 'forgot'">
      <p class="mt-2 text-ink-2">{{ __('Enter your email. If it has an account, we send a reset link.') }}</p>
      <UiForm v-if="!forgotDone" :summary="false" class="mt-10 grid gap-6" data-testid="forgot-form" @submit="sendReset">
        <UiInput
          v-model="forgotEmail"
          name="user"
          :label="__('Email')"
          required
          :required-message="__('Enter your email.')"
          :validate="checkPlainEmail"
          inputmode="email"
          autocomplete="username"
          autocapitalize="none"
          spellcheck="false"
          size="touch"
          class="auth-48"
          :readonly="!!busy"
          data-testid="forgot-email"
        />
        <AuthAlert :text="alerts.forgot" data-testid="forgot-alert" />
        <UiButton
          type="submit"
          variant="primary"
          size="touch"
          class="auth-48 w-full"
          :label="__('Send reset link')"
          :loading="busy === 'forgot'"
          :loading-text="__('Sending')"
          data-testid="forgot-submit"
        />
      </UiForm>
      <AuthDone v-else ref="done" :text="__('If this email has an account, a reset link is on its way. Check your inbox.')" />
      <p class="mt-10"><UiLink href="#login" standalone data-testid="forgot-back">{{ __('Back to sign in') }}</UiLink></p>
    </template>

    <!-- login with an email link (Frappe's System Settings "Login with email link") -->
    <template v-else-if="view === 'email-link'">
      <p class="mt-2 text-ink-2">{{ __('Enter your email. If it has an account, we send a link that signs you in.') }}</p>
      <UiForm v-if="!linkDone" :summary="false" class="mt-10 grid gap-6" data-testid="link-form" @submit="sendLink">
        <UiInput
          v-model="linkEmail"
          name="email"
          :label="__('Email')"
          required
          :required-message="__('Enter your email.')"
          :validate="checkPlainEmail"
          inputmode="email"
          autocomplete="username"
          autocapitalize="none"
          spellcheck="false"
          size="touch"
          class="auth-48"
          :readonly="!!busy"
          data-testid="link-email"
        />
        <AuthAlert :text="alerts.link" data-testid="link-alert" />
        <UiButton
          type="submit"
          variant="primary"
          size="touch"
          class="auth-48 w-full"
          :label="__('Send sign-in link')"
          :loading="busy === 'link'"
          :loading-text="__('Sending')"
          data-testid="link-submit"
        />
      </UiForm>
      <AuthDone v-else ref="done" :text="__('If this email has an account, a sign-in link is on its way. Check your inbox.')" />
      <p class="mt-10"><UiLink href="#login" standalone>{{ __('Back to sign in') }}</UiLink></p>
    </template>

    <!-- two-factor code -->
    <template v-else-if="view === 'otp'">
      <p class="mt-2 text-ink-2" data-testid="otp-prompt">{{ otp.prompt }}</p>
      <UiForm :summary="false" class="mt-10 grid gap-6" data-testid="otp-form" @submit="verifyCode">
        <UiInput
          v-model="otp.code"
          name="otp"
          :label="__('Code')"
          required
          :required-message="__('Enter the code.')"
          :validate="checkCode"
          inputmode="numeric"
          autocomplete="one-time-code"
          spellcheck="false"
          size="touch"
          class="auth-48"
          :readonly="!!busy"
          data-testid="otp-code"
        />
        <AuthAlert :text="alerts.otp" data-testid="otp-alert" />
        <UiButton
          type="submit"
          variant="primary"
          size="touch"
          class="auth-48 w-full"
          :label="__('Verify')"
          :loading="busy === 'otp'"
          :loading-text="__('Checking')"
          data-testid="otp-submit"
        />
      </UiForm>
      <p class="mt-10"><UiButton variant="quiet" size="touch" :label="__('Back to sign in')" @click="backToSignIn" /></p>
    </template>

    <!-- signed in, on the way -->
    <AuthDone v-else :text="okText" />
  </section>
</template>
