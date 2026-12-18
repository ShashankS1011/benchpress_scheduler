<script setup lang="ts">
// A Scheduler admin cannot read Email Account, so their view comes from what the app already answers (health, checklist).
import { computed, onMounted, ref } from 'vue'
import { createListResource, createResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import {
  UiButton,
  UiDataState,
  UiForm,
  UiInput,
  UiLink,
  UiPanel,
  UiSelect,
  UiSkeleton,
  UiSwitch,
  UiVisuallyHidden,
  stateOf,
} from '@/components/ui'
import { __, plural } from '@/i18n'
import { api } from '@/api'
import { errorMessage } from '@/lib/errors'
import { isSystemManager, session } from '@/stores/session'
import { brand } from '@/stores/branding'

type Security = 'starttls' | 'ssl' | 'none'
interface Account {
  sender_name: string
  email_id: string
  smtp_server?: string
  smtp_port?: number | null
  security?: Security
  login_id?: string
  no_auth?: boolean
  has_password?: boolean
}
interface Outgoing {
  state: 'not_set_up' | 'ready' | 'oauth' | 'site_config'
  editable: boolean
  can_edit: boolean
  account: Account | null
  mail_waiting: number
  mail_failed_7d: number
}
interface AccountRow {
  name: string
  email_id?: string | null
  auth_method?: string | null
  connected_app?: string | null
  smtp_server?: string | null
  smtp_port?: string | number | null
  use_tls?: number
  use_ssl_for_outgoing?: number
  login_id?: string | null
  login_id_is_different?: number
  no_smtp_authentication?: number
  /** Frappe answers a stored password masked ("****"). */
  password?: string | null
}
interface Health {
  email_ready: boolean
  mail_waiting: number
  mail_failed_7d: number
}
interface SetupState {
  workspace?: { steps?: { key: string; detail?: { account?: string } }[] } | null
}
interface QueueRow {
  status: string
  error?: string | null
}
interface Provider {
  value: string
  label: string
  server: string
  port: number
  security: Security
  /** How to get the password the server accepts (an app password for most providers). */
  help?: string
  link?: string
  linkLabel?: string
}

const ACCOUNT = 'Email Account'
const PROVIDERS: Provider[] = [
  {
    value: 'google',
    label: 'Google Workspace or Gmail',
    server: 'smtp.gmail.com',
    port: 587,
    security: 'starttls',
    help: 'Use an app password, not the account password. It needs 2-Step Verification on the account.',
    link: 'https://support.google.com/accounts/answer/185833',
    linkLabel: 'How to create an app password',
  },
  {
    value: 'microsoft',
    label: 'Microsoft 365 or Outlook',
    server: 'smtp.office365.com',
    port: 587,
    security: 'starttls',
    help: 'SMTP sign-in (SMTP AUTH) must be turned on for this mailbox in Microsoft 365.',
    link: 'https://learn.microsoft.com/exchange/clients-and-mobile-in-exchange-online/authenticated-client-smtp-submission',
    linkLabel: 'How to turn on SMTP sign-in',
  },
  {
    value: 'ses',
    label: 'Amazon SES',
    server: 'email-smtp.us-east-1.amazonaws.com',
    port: 587,
    security: 'starttls',
    help: 'Use your SES region in the server name, and the SMTP user name and password from the SES console.',
    link: 'https://docs.aws.amazon.com/ses/latest/dg/smtp-credentials.html',
    linkLabel: 'How to get SES SMTP credentials',
  },
  { value: 'other', label: 'Another mail server', server: '', port: 587, security: 'starttls' },
]
const providerOptions = PROVIDERS.map((option) => ({ value: option.value, label: __(option.label) }))
const securityOptions = [
  { value: 'starttls', label: __('STARTTLS (usually port 587)') },
  { value: 'ssl', label: __('SSL/TLS (usually port 465)') },
  { value: 'none', label: __('None (only inside a private network)') },
]

const staff = isSystemManager()
const accounts = createListResource<AccountRow>({
  doctype: ACCOUNT,
  fields: ['name', 'email_id', 'auth_method', 'connected_app', 'smtp_server', 'smtp_port', 'use_tls', 'use_ssl_for_outgoing', 'login_id', 'login_id_is_different', 'no_smtp_authentication', 'password'],
  filters: { enable_outgoing: 1, default_outgoing: 1 },
  pageLength: 1,
})
const accountCount = createResource<number>({ url: 'frappe.client.get_count' })
const renameAccount = createResource<string>({ url: 'frappe.client.rename_doc' })
const sendEmail = createResource<{ name: string }>({ url: 'frappe.core.doctype.communication.email.make' })
const queueRows = createListResource<QueueRow>({ doctype: 'Email Queue', fields: ['status', 'error'], pageLength: 1 })

const data = ref<Outgoing | null>(null)
/** The Email Account record the form edits, or null for a new one. */
const accountName = ref<string | null>(null)
const loading = ref(true)
const loadError = ref<unknown>(null)
const state = computed(() => stateOf({ loading: loading.value, data: data.value, error: loadError.value }))

const provider = ref('other')
const form = ref({ email_id: '', sender_name: '', smtp_server: '', smtp_port: '587', security: 'starttls' as Security, login_id: '', password: '', no_auth: false })
const saving = ref(false)
const fieldErrors = ref<Record<string, string>>({})
const formError = ref('')
const savedNote = ref('')

const testTo = ref('')
const testing = ref(false)
const testResult = ref<{ ok: boolean; text: string } | null>(null)

const current = computed(() => PROVIDERS.find((option) => option.value === provider.value) || PROVIDERS[PROVIDERS.length - 1])
const ready = computed(() => data.value?.state === 'ready' || data.value?.state === 'oauth' || data.value?.state === 'site_config')
const editable = computed(() => !!data.value?.can_edit && (data.value.state === 'not_set_up' || data.value.state === 'ready'))
const hasPassword = computed(() => !!data.value?.account?.has_password)

function guessProvider(server: string): string {
  const host = server.toLowerCase()
  if (host === 'smtp.gmail.com') return 'google'
  if (host === 'smtp.office365.com' || host === 'smtp-mail.outlook.com') return 'microsoft'
  if (host.startsWith('email-smtp.') && host.endsWith('.amazonaws.com')) return 'ses'
  return 'other'
}

/** No row: an account from the site's configuration file (email works), or none. */
function fromRow(row: AccountRow | undefined, health: Health): Outgoing {
  const counts = { mail_waiting: health.mail_waiting || 0, mail_failed_7d: health.mail_failed_7d || 0, can_edit: true }
  accountName.value = row?.name || null
  if (!row) return { ...counts, state: health.email_ready ? 'site_config' : 'not_set_up', editable: false, account: null }
  const oauth = row.auth_method === 'OAuth' || !!row.connected_app
  const port = String(row.smtp_port ?? '')
  return {
    ...counts,
    state: oauth ? 'oauth' : 'ready',
    editable: !oauth,
    account: {
      sender_name: row.name,
      email_id: row.email_id || '',
      smtp_server: row.smtp_server || '',
      smtp_port: /^\d+$/.test(port) ? Number(port) : null,
      security: row.use_ssl_for_outgoing ? 'ssl' : row.use_tls ? 'starttls' : 'none',
      login_id: row.login_id_is_different ? row.login_id || '' : '',
      no_auth: !!row.no_smtp_authentication,
      has_password: !oauth && !!row.password,
    },
  }
}

function fromChecklist(health: Health, name: string): Outgoing {
  return {
    state: health.email_ready ? (name ? 'ready' : 'site_config') : 'not_set_up',
    editable: false,
    can_edit: false,
    account: name ? { sender_name: name, email_id: '' } : null,
    mail_waiting: health.mail_waiting || 0,
    mail_failed_7d: health.mail_failed_7d || 0,
  }
}

function fill(out: Outgoing) {
  data.value = out
  const account = out.account
  form.value = {
    email_id: account?.email_id || '',
    sender_name: account?.sender_name || '',
    smtp_server: account?.smtp_server || '',
    smtp_port: account?.smtp_port ? String(account.smtp_port) : '587',
    security: account?.security || 'starttls',
    login_id: account?.login_id || '',
    password: '',
    no_auth: !!account?.no_auth,
  }
  provider.value = account?.smtp_server ? guessProvider(account.smtp_server) : 'google'
  if (!account?.smtp_server) pickProvider('google')
}

async function read(): Promise<Outgoing> {
  if (staff) {
    const [health] = await Promise.all([api.get<Health>('admin.get_health'), accounts.reload()])
    return fromRow(accounts.data?.[0], health)
  }
  const [health, setup] = await Promise.all([api.get<Health>('admin.get_health'), api.get<SetupState>('host.get_setup_state')])
  return fromChecklist(health, setup?.workspace?.steps?.find((step) => step.key === 'email')?.detail?.account || '')
}

async function load() {
  loading.value = true
  loadError.value = null
  try {
    fill(await read())
  } catch (error) {
    loadError.value = error
  } finally {
    loading.value = false
  }
}
onMounted(() => {
  testTo.value = session.user && session.user.includes('@') ? session.user : ''
  load()
})

function pickProvider(value: unknown) {
  provider.value = String(value)
  const chosen = current.value
  if (chosen.value === 'other') return
  form.value.smtp_server = chosen.server
  form.value.smtp_port = String(chosen.port)
  form.value.security = chosen.security
  form.value.no_auth = false
}

const EMAIL = /^[^\s@<>()",;]+@[^\s@<>()",;]+\.[^\s@<>()",;]+$/
const HOST = /^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.:-]*[A-Za-z0-9])?$/
const SENDER_NAME_MAX = 100
const MESSAGES = {
  email_id: () => __('Enter the email address mail is sent from.'),
  sender_name: () => __('Enter a sender name of up to {0} characters, without < > " @ , ; or slashes.', [SENDER_NAME_MAX]),
  sender_taken: () => __('Another email account already uses this sender name. Choose another.'),
  email_taken: () => __('This address already has an email account. Use another address.'),
  smtp_server: () => __("Enter the mail server's host name, for example smtp.gmail.com."),
  smtp_port: () => __('Enter a port from 1 to 65535, usually 587.'),
  login_id: () => __('The user name is too long.'),
  login_needed: () => __('Enter the user name, or leave it empty to sign in with the email address.'),
  password_needed: () => __('Enter the password (an app password for Gmail and Microsoft 365).'),
  password_long: () => __('The password is too long.'),
  refused_login: () => __('The mail server refused the user name or password. Check them and try again.'),
  unreachable: () => __('Could not reach the mail server. Check the server, port and security.'),
}

/** The shape of each value, checked before Frappe is asked. */
function check(): Record<string, string> {
  const values = form.value
  const out: Record<string, string> = {}
  const email = values.email_id.trim()
  if (!EMAIL.test(email) || email.length > 254) out.email_id = MESSAGES.email_id()
  const sender = values.sender_name.trim()
  if (!sender || sender.length > SENDER_NAME_MAX || /[<>"@,;\\/\r\n]/.test(sender)) out.sender_name = MESSAGES.sender_name()
  if (!HOST.test(values.smtp_server.trim())) out.smtp_server = MESSAGES.smtp_server()
  const port = Number(values.smtp_port)
  if (!/^\d+$/.test(values.smtp_port.trim()) || port < 1 || port > 65535) out.smtp_port = MESSAGES.smtp_port()
  if (!values.no_auth && values.login_id.trim().length > 254) out.login_id = MESSAGES.login_id()
  if (!values.no_auth && values.password.length > 500) out.password = MESSAGES.password_long()
  else if (!values.no_auth && !values.password && !hasPassword.value) out.password = MESSAGES.password_needed()
  return out
}

/** One of Frappe's Email Account refusals, by the field it is about; null when it names none. */
function fieldOf(error: unknown): Record<string, string> | null {
  const failure = error as { exc_type?: string; messages?: string[]; message?: string }
  const text = [...(failure?.messages || []), failure?.message || ''].join(' ')
  const excType = failure?.exc_type
  if (excType === 'InvalidEmailCredentials' || /credential|authenticat/i.test(text)) return { password: MESSAGES.refused_login() }
  if (/password is required/i.test(text)) return { password: MESSAGES.password_needed() }
  if (/mail server or port|smtp server is required|could not connect/i.test(text)) return { smtp_server: MESSAGES.unreachable() }
  if (/login id is required/i.test(text)) return { login_id: MESSAGES.login_needed() }
  if (excType === 'InvalidEmailAddressError') return { email_id: MESSAGES.email_id() }
  if (excType === 'DuplicateEntryError' || excType === 'UniqueValidationError' || /select another name/i.test(text)) return { sender_name: MESSAGES.sender_taken() }
  return null
}

function showSaveError(error: unknown, savedName: string) {
  const field = fieldOf(error)
  if (field) fieldErrors.value = field
  const refused = field ? '' : (error as { status?: number })?.status === 417 ? __('The mail server refused the settings: {0}', [errorMessage(error)]) : errorMessage(error)
  // the rename went through before the rest was refused: say exactly what is saved
  const partial = savedName ? __('The new sender name, {0}, is saved. Nothing else is saved yet.', [savedName]) : ''
  formError.value = [partial, refused].filter(Boolean).join(' ')
}

async function save() {
  fieldErrors.value = {}
  formError.value = ''
  savedNote.value = ''
  testResult.value = null
  const errors = check()
  if (Object.keys(errors).length) {
    fieldErrors.value = errors
    return
  }
  const values = form.value
  const email = values.email_id.trim().toLowerCase()
  const sender = values.sender_name.trim()
  const login = values.no_auth ? '' : values.login_id.trim()
  const differentLogin = !!login && login.toLowerCase() !== email
  const changes: Record<string, unknown> = {
    email_id: email,
    enable_outgoing: 1,
    default_outgoing: 1,
    service: '',
    smtp_server: values.smtp_server.trim().toLowerCase(),
    smtp_port: String(Number(values.smtp_port)),
    use_tls: values.security === 'starttls' ? 1 : 0,
    use_ssl_for_outgoing: values.security === 'ssl' ? 1 : 0,
    no_smtp_authentication: values.no_auth ? 1 : 0,
    login_id_is_different: differentLogin ? 1 : 0,
    login_id: differentLogin ? login : null,
    awaiting_password: 0,
    always_use_account_email_id_as_sender: 1,
  }
  // Frappe keeps the stored password when the field is left out; an empty value removes it (a relay needs none)
  if (values.no_auth) changes.password = ''
  else if (values.password) changes.password = values.password
  saving.value = true
  let renamedTo = ''
  try {
    const name = accountName.value
    if (!name) {
      if (await accountCount.submit({ doctype: ACCOUNT, filters: { email_id: email } })) {
        fieldErrors.value = { email_id: MESSAGES.email_taken() }
        return
      }
      // no read tracker: Frappe would add a tracking link to the test email
      await accounts.insert.submit({ ...changes, email_account_name: sender, enable_incoming: 0, auth_method: 'Basic', track_email_status: 0 })
    } else {
      // renamed first, because Frappe refuses a taken name there before anything else is changed
      if (sender !== name) {
        await renameAccount.submit({ doctype: ACCOUNT, old_name: name, new_name: sender })
        accountName.value = renamedTo = sender
        if (data.value?.account) data.value.account.sender_name = sender
      }
      await accounts.setValue.submit({ name: accountName.value, ...changes })
    }
    fill(await read())
    savedNote.value = __('Saved. The mail server accepted the sign-in.')
  } catch (error) {
    showSaveError(error, renamedTo)
  } finally {
    saving.value = false
  }
}

function escapeHtml(text: string) {
  const entities: Record<string, string> = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }
  return text.replace(/[&<>"']/g, (character) => entities[character])
}

/** Why the mail server did not take the test email, from the last line of the queue row's error. */
function queueError(error: string): string {
  const last = error.trim().split('\n').filter(Boolean).pop() || ''
  if (/InvalidEmailCredentials|credential|authenticat/i.test(last)) return MESSAGES.refused_login()
  if (/mail server or port|connect/i.test(last)) return MESSAGES.unreachable()
  return __('The mail server refused the settings: {0}', [last.replace(/^[\w.]+(Error|Exception): /, '').slice(0, 200)])
}

async function sendTest() {
  testResult.value = null
  const to = testTo.value.trim()
  if (!EMAIL.test(to)) {
    testResult.value = { ok: false, text: __('Enter the address to send the test email to.') }
    return
  }
  const account = data.value?.account
  const organisation = (brand.organisation_name || 'Benchpress Scheduler').trim()
  const lines = [
    __('Your workspace can send email.'),
    account?.email_id ? __('Booking confirmations, reminders and host invitations are sent from {0}.', [account.email_id]) : '',
    __('You can delete this message.'),
  ].filter(Boolean)
  testing.value = true
  try {
    // sent now; Frappe records the mail server's answer on the queue row, not in this answer
    const sent = await sendEmail.submit({
      recipients: to,
      subject: __('Test email from {0}', [organisation]),
      content: lines.map((line) => `<p>${escapeHtml(line)}</p>`).join(''),
      send_email: 1,
      now: 1,
      ...(account?.email_id && account.sender_name ? { sender: `${account.sender_name} <${account.email_id}>` } : {}),
    })
    queueRows.update({ filters: { communication: sent?.name } })
    await queueRows.reload()
    const queued = queueRows.data?.[0]
    if (queued && queued.status !== 'Sent' && queued.error) testResult.value = { ok: false, text: queueError(queued.error) }
    else testResult.value = { ok: true, text: __('Sent to {0}. If it is not in the inbox in a few minutes, look in the spam folder.', [to]) }
  } catch (error) {
    const excType = (error as { exc_type?: string })?.exc_type
    testResult.value = { ok: false, text: excType === 'InvalidEmailAddressError' ? __('Enter the address to send the test email to.') : errorMessage(error) }
  } finally {
    testing.value = false
  }
}

const statusLine = computed(() => {
  const outgoing = data.value
  if (!outgoing) return ''
  const account = outgoing.account
  if (outgoing.state === 'not_set_up') return __('No email account yet. No booking confirmations, reminders or invitations are sent.')
  const who = account?.sender_name ? (account.email_id ? `${account.sender_name} <${account.email_id}>` : account.sender_name) : account?.email_id || ''
  if (outgoing.state === 'oauth') return __('Mail goes out from {0}, which signs in with Google. To use another account, disconnect it in Calendars and apps first.', [who])
  if (outgoing.state === 'site_config') return __("Mail goes out through the mail server set in this site's configuration file.")
  return __('Mail goes out from {0}.', [who])
})
const waitingLine = computed(() => {
  const outgoing = data.value
  if (!outgoing) return ''
  const parts: string[] = []
  if (outgoing.mail_waiting) parts.push(plural(outgoing.mail_waiting, '{0} email is waiting and goes out once email works.', '{0} emails are waiting and go out once email works.'))
  if (outgoing.mail_failed_7d) parts.push(plural(outgoing.mail_failed_7d, '{0} booking email failed in the last 7 days.', '{0} booking emails failed in the last 7 days.'))
  return parts.join(' ')
})
const passwordHelp = computed(() =>
  [hasPassword.value ? __('A password is saved. Type a new one only to replace it.') : '', __('It is never shown again after you save.')].filter(Boolean).join(' '),
)
</script>

<template>
  <div data-testid="page-email">
    <PageHeader :title="__('Email')" :subtitle="__('The account booking confirmations, reminders and host invitations are sent from.')" />

    <UiDataState :state="state" :label="__('Email settings')" data-testid="email-state" @retry="load">
      <template #loading>
        <UiVisuallyHidden>{{ __('Loading {0}', [__('Email')]) }}</UiVisuallyHidden>
        <div class="grid max-w-[45rem] gap-6" aria-hidden="true">
          <UiSkeleton :rows="1" height="h-24" :delay="1000" :announce="false" />
          <UiSkeleton :rows="1" height="h-72" :delay="1000" :announce="false" />
        </div>
      </template>

      <div v-if="data" class="grid max-w-[45rem] gap-6">
        <div role="status" class="flex items-start gap-3 rounded-surface bg-sunk p-4 text-sm" data-testid="email-status" :data-ready="ready ? '1' : '0'">
          <span class="mt-0.5 size-4 shrink-0" :class="ready ? 'lucide-circle-check text-ok' : 'lucide-triangle-alert text-warn'" aria-hidden="true"></span>
          <div class="min-w-0 flex-1">
            <p class="break-words font-medium text-ink">{{ statusLine }}</p>
            <p v-if="waitingLine" class="mt-1 text-ink-2" data-testid="email-waiting">{{ waitingLine }}</p>
          </div>
        </div>

        <!-- A Scheduler admin: who sets it up and what to ask for -->
        <p v-if="!data.can_edit && data.state === 'not_set_up'" class="text-sm text-ink-2" data-testid="email-ask">
          {{ __('Your site administrator sets up the sending account. Ask them to add one in Settings, Email, and tell them the address mail should come from.') }}
        </p>

        <UiForm v-if="editable" :errors="fieldErrors" :summary="false" class="grid gap-6" autocomplete="off" data-testid="email-form" @submit="save">
          <UiPanel :title="__('Sending account')">
            <div class="grid gap-5">
              <div class="grid gap-5 sm:grid-cols-2">
                <UiInput
                  v-model="form.email_id"
                  name="email_id"
                  type="email"
                  :label="__('Email address')"
                  :help="__('Mail is sent from this address. Replies go to the host of the booking.')"
                  autocomplete="off"
                  spellcheck="false"
                  data-testid="email-address"
                />
                <UiInput
                  v-model="form.sender_name"
                  name="sender_name"
                  :label="__('Sender name')"
                  :help="__('Shown as the sender of invitations and other workspace mail, for example your company name.')"
                  data-testid="email-sender"
                />
              </div>
            </div>
          </UiPanel>

          <UiPanel :title="__('Mail server')">
            <div class="grid gap-5">
              <div class="grid gap-2">
                <UiSelect
                  :model-value="provider"
                  :options="providerOptions"
                  :label="__('Mail provider')"
                  :help="__('Fills in the server, port and security. You can still change them.')"
                  data-testid="email-provider"
                  @update:model-value="pickProvider"
                />
                <p v-if="current.help" class="text-sm text-ink-2" data-testid="email-provider-help">
                  {{ __(current.help) }}
                  <UiLink v-if="current.link" :href="current.link" external>{{ __(current.linkLabel || '') }}</UiLink>
                </p>
              </div>
              <div class="grid gap-5 sm:grid-cols-[minmax(0,1fr)_8rem]">
                <UiInput v-model="form.smtp_server" name="smtp_server" :label="__('Server')" spellcheck="false" autocomplete="off" data-testid="email-server" />
                <UiInput v-model="form.smtp_port" name="smtp_port" :label="__('Port')" inputmode="numeric" class="tabular-nums" data-testid="email-port" />
              </div>
              <UiSelect
                :model-value="form.security"
                :options="securityOptions"
                name="security"
                :label="__('Security')"
                data-testid="email-security"
                @update:model-value="(value) => (form.security = String(value) as Security)"
              />
              <UiSwitch
                v-model="form.no_auth"
                :label="__('The server needs no sign-in')"
                :help="__('Only for a relay inside your own network. Every public provider needs a sign-in.')"
                data-testid="email-no-auth"
              />
              <div v-if="!form.no_auth" class="grid gap-5 sm:grid-cols-2">
                <UiInput
                  v-model="form.login_id"
                  name="login_id"
                  :label="__('User name')"
                  optional
                  :help="__('Leave empty to sign in with the email address.')"
                  autocomplete="off"
                  spellcheck="false"
                  data-testid="email-login"
                />
                <UiInput
                  v-model="form.password"
                  name="password"
                  type="password"
                  :label="__('Password')"
                  :optional="hasPassword"
                  :help="passwordHelp"
                  autocomplete="new-password"
                  spellcheck="false"
                  data-testid="email-password"
                />
              </div>
            </div>
          </UiPanel>

          <p v-if="formError" role="alert" class="text-sm font-medium text-danger" data-testid="email-error">
            <span class="lucide-circle-alert me-1.5 inline-block size-4 align-[-3px]" aria-hidden="true"></span>{{ formError }}
          </p>
          <div class="flex flex-wrap items-center gap-3">
            <UiButton type="submit" variant="primary" :label="__('Save and check')" :loading="saving" data-testid="email-save" />
            <p v-if="savedNote" role="status" class="text-sm text-ink-2" data-testid="email-saved">{{ savedNote }}</p>
          </div>
        </UiForm>

        <UiPanel v-if="data.can_edit && ready" :title="__('Send a test email')" data-testid="email-test">
          <form class="grid gap-3" @submit.prevent="sendTest">
            <div class="flex flex-wrap items-end gap-3">
              <UiInput v-model="testTo" type="email" class="min-w-0 flex-1 basis-60" :label="__('Send to')" spellcheck="false" data-testid="email-test-to" />
              <UiButton type="submit" :label="__('Send test email')" :loading="testing" data-testid="email-test-send" />
            </div>
            <p
              v-if="testResult"
              :role="testResult.ok ? 'status' : 'alert'"
              class="text-sm"
              :class="testResult.ok ? 'text-ink-2' : 'font-medium text-danger'"
              data-testid="email-test-result"
            >
              {{ testResult.text }}
            </p>
          </form>
        </UiPanel>
      </div>
    </UiDataState>
  </div>
</template>
