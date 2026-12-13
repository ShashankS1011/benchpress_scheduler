<script setup lang="ts">
// Saved through frappe.client; the Scheduler Settings controller names every wrong field (sched_error data.fields).
import { computed, onMounted, ref } from 'vue'
import { createDocumentResource, createListResource, createResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import {
  UiAlertDialog,
  UiBadge,
  UiButton,
  UiDataState,
  UiForm,
  UiInput,
  UiLink,
  UiPanel,
  UiSkeleton,
  UiSwitch,
  UiVisuallyHidden,
  stateOf,
} from '@/components/ui'
import { __ } from '@/i18n'
import { api } from '@/api'
import { errorMessage } from '@/lib/errors'
import { session } from '@/stores/session'

const SETTINGS = 'Scheduler Settings'
const WEBSITE = 'Website Settings'
const ADMIN_ROLE = 'Scheduler Admin'
const PRODUCT_PAGE = 'product'

interface SettingsDoc {
  jitsi_base_url?: string | null
  pending_expiry_hours?: number | null
  turnstile_site_key?: string | null
  /** Frappe answers a stored secret masked ("****"). */
  turnstile_secret_key?: string | null
}
interface WebsiteDoc {
  disable_signup?: number | null
  home_page?: string | null
}
interface UserRow {
  name: string
  full_name?: string
  email?: string
  last_login?: string | null
}
interface System {
  jitsi_base_url: string
  pending_expiry_hours: number
  turnstile_site_key: string
  has_turnstile_secret: boolean
  bot_check_on: boolean
  allow_signup: boolean
  show_product_page: boolean
}
interface Admin {
  user: string
  full_name: string
  email: string
  is_host: boolean
  signed_in: boolean
  is_you: boolean
}

const settingsDoc = createDocumentResource<SettingsDoc>({ doctype: SETTINGS, name: SETTINGS, auto: false })
const websiteDoc = createDocumentResource<WebsiteDoc>({ doctype: WEBSITE, name: WEBSITE, auto: false })
const websitePermission = createResource<{ has_permission: boolean }>({ url: 'frappe.client.has_permission', method: 'GET' })
const adminUsers = createListResource<UserRow>({
  doctype: 'User',
  fields: ['name', 'full_name', 'email', 'last_login'],
  filters: [
    ['Has Role', 'role', '=', ADMIN_ROLE],
    ['enabled', '=', 1],
    ['name', 'not in', ['Administrator', 'Guest']],
  ],
  pageLength: 500,
})
const hostRows = createListResource<{ user: string }>({ doctype: 'Scheduler Host', fields: ['user'], pageLength: 500 })
const userValue = createResource<{ name?: string; enabled?: number }>({ url: 'frappe.client.get_value' })
const addRole = createResource({ url: 'frappe.core.doctype.user.user.bulk_add_roles' })
const removeRole = createResource({ url: 'frappe.core.doctype.user.user.bulk_remove_roles' })
// A new address is invited like a host (People): Frappe's User Invitation, sent at once, the role given on accepting
const inviteByEmail = createResource<{
  invited_emails?: string[]
  pending_invite_emails?: string[]
  accepted_invite_emails?: string[]
  disabled_user_emails?: string[]
}>({ url: 'frappe.core.api.user_invitation.invite_by_email' })

const data = ref<System | null>(null)
/** Website Settings is Frappe's Website Manager's: the switches show only to someone who may change it. */
const canChangeWebsite = ref(false)
const homePage = ref('')
const admins = ref<Admin[]>([])
const loading = ref(true)
const loadError = ref<unknown>(null)
const state = computed(() => stateOf({ loading: loading.value, data: data.value, error: loadError.value }))

const form = ref({ jitsi_base_url: '', pending_expiry_hours: '48', turnstile_site_key: '', turnstile_secret_key: '' })
const saving = ref(false)
const saveError = ref<unknown>(null)
const formError = ref('')
const savedNote = ref('')

function isProductPage(value: string | null | undefined) {
  return (value || '').replace(/^[\s/]+|[\s/]+$/g, '') === PRODUCT_PAGE
}

function settingsFrom(settings: SettingsDoc | null) {
  const siteKey = settings?.turnstile_site_key || ''
  const hasSecret = !!settings?.turnstile_secret_key
  return {
    jitsi_base_url: settings?.jitsi_base_url || 'https://meet.jit.si',
    pending_expiry_hours: Number(settings?.pending_expiry_hours || 48),
    turnstile_site_key: siteKey,
    has_turnstile_secret: hasSecret,
    bot_check_on: !!(siteKey && hasSecret),
  }
}
function websiteFrom(website: WebsiteDoc | null) {
  homePage.value = website?.home_page || ''
  return { allow_signup: !Number(website?.disable_signup ?? 1), show_product_page: isProductPage(website?.home_page) }
}

function fill() {
  data.value = { allow_signup: false, show_product_page: false, ...data.value, ...settingsFrom(settingsDoc.doc) }
  const system = data.value
  form.value = {
    jitsi_base_url: system.jitsi_base_url,
    pending_expiry_hours: String(system.pending_expiry_hours),
    turnstile_site_key: system.turnstile_site_key,
    turnstile_secret_key: '',
  }
}

async function fetchAdmins(): Promise<Admin[]> {
  await adminUsers.reload()
  const unique = [...new Map((adminUsers.data || []).map((user) => [user.name, user])).values()]
  const names = unique.map((user) => user.name)
  let hosts = new Set<string>()
  if (names.length) {
    hostRows.update({ filters: [['user', 'in', names]] })
    await hostRows.reload()
    hosts = new Set((hostRows.data || []).map((host) => host.user))
  }
  return unique
    .map((user) => ({
      user: user.name,
      full_name: user.full_name || user.name,
      email: user.email || user.name,
      is_host: hosts.has(user.name),
      signed_in: !!user.last_login,
      is_you: user.name === session.user,
    }))
    .sort((first, second) => first.full_name.toLowerCase().localeCompare(second.full_name.toLowerCase()))
}

async function loadWebsite() {
  const permission = await websitePermission.submit({ doctype: WEBSITE, docname: WEBSITE, perm_type: 'write' })
  canChangeWebsite.value = !!permission?.has_permission
  if (canChangeWebsite.value) await websiteDoc.reload()
  return canChangeWebsite.value ? websiteDoc.doc : null
}

async function load() {
  loading.value = true
  loadError.value = null
  try {
    const [, website, adminList] = await Promise.all([settingsDoc.reload(), loadWebsite(), fetchAdmins()])
    data.value = { ...settingsFrom(settingsDoc.doc), ...websiteFrom(website) }
    fill()
    admins.value = adminList
  } catch (error) {
    loadError.value = error
  } finally {
    loading.value = false
  }
}
onMounted(load)

function namesFields(error: unknown) {
  const fields = (error as { data?: { fields?: unknown } })?.data?.fields
  return !!fields && typeof fields === 'object' && Object.keys(fields as object).length > 0
}

async function saveSettings(values: Record<string, unknown>) {
  saveError.value = null
  formError.value = ''
  savedNote.value = ''
  saving.value = true
  try {
    await settingsDoc.setValue.submit(values)
    fill()
    savedNote.value = __('Saved')
  } catch (error) {
    if (namesFields(error)) saveError.value = error
    else formError.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}
function save() {
  const values = form.value
  const changes: Record<string, unknown> = {
    jitsi_base_url: values.jitsi_base_url.trim(),
    pending_expiry_hours: values.pending_expiry_hours.trim(),
    turnstile_site_key: values.turnstile_site_key.trim(),
  }
  // Frappe keeps the stored secret when the field is left out; an empty value would remove it
  if (values.turnstile_secret_key.trim()) changes.turnstile_secret_key = values.turnstile_secret_key.trim()
  return saveSettings(changes)
}
const offOpen = ref(false)
async function turnOff() {
  await saveSettings({ turnstile_site_key: '', turnstile_secret_key: '' })
  offOpen.value = false
}
const secretHelp = computed(() =>
  [data.value?.has_turnstile_secret ? __('A secret key is saved. Type a new one only to replace it.') : '', __('It is never shown again after you save.')]
    .filter(Boolean)
    .join(' '),
)

type SwitchKey = 'allow_signup' | 'show_product_page'
const switching = ref<SwitchKey | ''>('')
const switchNote = ref('')
const switchError = ref('')
const siteAddress = window.location.host
async function flip(key: SwitchKey, value: boolean) {
  if (!data.value) return
  switchNote.value = ''
  switchError.value = ''
  let changes: Record<string, unknown> | null
  if (key === 'allow_signup') changes = { disable_signup: value ? 0 : 1 }
  // off clears only our page: a home page someone else set stays
  else changes = value ? { home_page: PRODUCT_PAGE } : isProductPage(homePage.value) ? { home_page: '' } : null
  switching.value = key
  try {
    if (changes) await websiteDoc.setValue.submit(changes)
    data.value = { ...data.value, ...websiteFrom(websiteDoc.doc) }
    switchNote.value = __('Saved')
  } catch (error) {
    switchError.value = errorMessage(error)
  } finally {
    switching.value = ''
  }
}

const newEmail = ref('')
const newName = ref('')
const adding = ref(false)
const addErrors = ref<Record<string, string>>({})
const addNote = ref('')
const EMAIL = /^[^\s@<>()",;]+@[^\s@<>()",;]+\.[^\s@<>()",;]+$/

interface NewAdminCheck {
  errors?: Record<string, string>
  /** The existing account, or null for a new address. */
  user?: { name: string } | null
}

/** What stops the add before anything is saved, and the existing account if there is one. */
async function checkNewAdmin(address: string, name: string): Promise<NewAdminCheck> {
  if (!EMAIL.test(address) || address.length > 140) return { errors: { email: __('Enter a valid email address.') } }
  // Frappe answers {} when no account has this address
  const user = await userValue.submit({ doctype: 'User', fieldname: ['name', 'enabled'], filters: { name: address } })
  if (user?.name) {
    if (!user.enabled) return { errors: { email: __('This account is turned off. Turn it on first.') } }
    if (admins.value.some((admin) => admin.user === user.name)) return { errors: { email: __('This person is already a Scheduler Admin.') } }
    return { user: { name: user.name } }
  }
  if (!name) return { errors: { full_name: __('Full name is required.') } }
  if (name.length > 140) return { errors: { full_name: __('{0} can have at most {1} characters.', [__('Full name'), 140]) } }
  return { user: null }
}

/** Why the invitation was not sent, or '' when it went out. Frappe sends it at once, so it needs outgoing email. */
async function inviteAdmin(address: string, name: string): Promise<string> {
  const health = await api.get<{ email_ready: boolean }>('admin.get_health')
  if (!health?.email_ready) return __('Outgoing email is not set up yet, so no invitation can be sent. Set up the email account in Settings › Email first.')
  const r = await inviteByEmail.submit({
    emails: address,
    roles: [ADMIN_ROLE],
    redirect_to_path: '/scheduler',
    app_name: 'benchpress_scheduler',
    host_full_name: name,
  })
  if (r?.invited_emails?.includes(address)) return ''
  if (r?.pending_invite_emails?.includes(address)) return __('This address already has an invitation waiting.')
  if (r?.accepted_invite_emails?.includes(address)) return __('This address already accepted an invitation.')
  if (r?.disabled_user_emails?.includes(address)) return __('This account is turned off. Turn it on first.')
  return __('{0} was not invited.', [address])
}

async function addAdmin() {
  addErrors.value = {}
  addNote.value = ''
  const address = newEmail.value.trim().toLowerCase()
  const name = newName.value.trim()
  adding.value = true
  try {
    const checked = await checkNewAdmin(address, name)
    if (checked.errors) {
      addErrors.value = checked.errors
      return
    }
    if (checked.user) {
      await addRole.submit({ users: [checked.user.name], roles: [ADMIN_ROLE] })
      admins.value = await fetchAdmins()
      addNote.value = __('{0} is now a Scheduler Admin.', [address])
    } else {
      const refused = await inviteAdmin(address, name)
      if (refused) {
        addErrors.value = { email: refused }
        return
      }
      addNote.value = __('{0} is invited as a Scheduler Admin. They become one when they accept the email invitation.', [address])
    }
    newEmail.value = ''
    newName.value = ''
  } catch (error) {
    const excType = (error as { exc_type?: string })?.exc_type
    addErrors.value = {
      email:
        excType === 'InvalidEmailAddressError'
          ? __('Enter a valid email address.')
          : excType === 'DuplicateEntryError'
            ? __('A user with this email already exists.')
            : errorMessage(error),
    }
  } finally {
    adding.value = false
  }
}
const removing = ref<Admin | null>(null)
const removeError = ref('')
const removeBusy = ref(false)
async function confirmRemove() {
  if (!removing.value) return
  removeError.value = ''
  removeBusy.value = true
  try {
    await removeRole.submit({ users: [removing.value.user], roles: [ADMIN_ROLE] })
    admins.value = await fetchAdmins()
    removing.value = null
  } catch (error) {
    removeError.value = errorMessage(error)
  } finally {
    removeBusy.value = false
  }
}
const removeOpen = computed({
  get: () => !!removing.value,
  set: (open: boolean) => {
    if (!open) removing.value = null
  },
})
</script>

<template>
  <div data-testid="page-system">
    <PageHeader :title="__('System')" :subtitle="__('Site settings for Benchpress staff. Workspace admins do not see this section.')" />

    <UiDataState :state="state" :label="__('System settings')" data-testid="system-state" @retry="load">
      <template #loading>
        <UiVisuallyHidden>{{ __('Loading {0}', [__('System')]) }}</UiVisuallyHidden>
        <div class="grid max-w-[45rem] gap-6" aria-hidden="true">
          <UiSkeleton v-for="n in 3" :key="n" :rows="1" height="h-36" :delay="1000" :announce="false" />
        </div>
      </template>

      <div v-if="data" class="grid max-w-[45rem] gap-6">
        <UiForm :server-error="saveError" :summary="false" class="grid gap-6" autocomplete="off" data-testid="system-form" @submit="save">
          <UiPanel :title="__('Bot check')">
            <template #actions>
              <UiBadge
                :tone="data?.bot_check_on ? 'success' : 'neutral'"
                :label="data?.bot_check_on ? __('On') : __('Off')"
                data-testid="bot-check-state"
              />
            </template>
            <div class="grid gap-5">
              <p class="text-sm text-ink-2">
                {{ __('Cloudflare Turnstile asks booking pages to prove a person is booking, without a puzzle. With both keys saved it is on for every booking page.') }}
                <UiLink href="https://developers.cloudflare.com/turnstile/get-started/" external>{{ __('How to get the keys') }}</UiLink>
              </p>
              <div class="grid gap-5 sm:grid-cols-2">
                <UiInput v-model="form.turnstile_site_key" name="turnstile_site_key" :label="__('Site key')" spellcheck="false" autocomplete="off" data-testid="f-turnstile-site" />
                <UiInput
                  v-model="form.turnstile_secret_key"
                  name="turnstile_secret_key"
                  type="password"
                  :label="__('Secret key')"
                  :optional="!!data?.has_turnstile_secret"
                  :help="secretHelp"
                  spellcheck="false"
                  autocomplete="new-password"
                  data-testid="f-turnstile-secret"
                />
              </div>
              <div v-if="data?.bot_check_on">
                <UiButton size="sm" :label="__('Turn off the bot check')" data-testid="bot-check-off" @click="offOpen = true" />
              </div>
            </div>
          </UiPanel>

          <UiPanel :title="__('Video meetings')">
            <UiInput
              v-model="form.jitsi_base_url"
              name="jitsi_base_url"
              :label="__('Jitsi server')"
              :help="__('Jitsi video links are made on this server. https://meet.jit.si is the free public one; use your own for meetings that stay in your company.')"
              spellcheck="false"
              data-testid="f-jitsi"
            />
          </UiPanel>

          <UiPanel :title="__('Booking requests')">
            <UiInput
              v-model="form.pending_expiry_hours"
              name="pending_expiry_hours"
              :label="__('A request expires after')"
              :suffix="__('hours')"
              inputmode="numeric"
              class="max-w-60 tabular-nums"
              :help="__('For event types that need the host to accept. A request nobody accepts or declines in time expires, and its time is free again. 1 to 720 hours.')"
              data-testid="f-expiry"
            />
          </UiPanel>

          <p v-if="formError" role="alert" class="text-sm font-medium text-danger" data-testid="system-error">
            <span class="lucide-circle-alert me-1.5 inline-block size-4 align-[-3px]" aria-hidden="true"></span>{{ formError }}
          </p>
          <div class="flex flex-wrap items-center gap-3">
            <UiButton type="submit" variant="primary" :label="__('Save')" :loading="saving && !offOpen" data-testid="system-save" />
            <p v-if="savedNote" role="status" class="text-sm text-ink-2" data-testid="system-saved">{{ savedNote }}</p>
          </div>
        </UiForm>

        <UiPanel :title="__('Sign-in and the site address')" data-testid="access-panel">
          <p v-if="!canChangeWebsite" class="text-sm text-ink-2" data-testid="access-who">
            {{ __('Only someone with the Website Manager role can change who may create an account and what the site address shows.') }}
          </p>
          <div v-else class="grid gap-5">
            <UiSwitch
              :model-value="!!data?.allow_signup"
              :disabled="!!switching"
              :label="__('Allow people to create an account')"
              :help="__('People can then create an account on the sign-in page with their email. A new account cannot open Scheduler: it sees a page that says a Scheduler admin in the workspace gives access. Off: people join only by invite.')"
              data-testid="sw-signup"
              @update:model-value="(on: boolean) => flip('allow_signup', on)"
            />
            <UiSwitch
              :model-value="!!data?.show_product_page"
              :disabled="!!switching"
              :label="__('Show the product page at the site address')"
              :help="__('Visitors who are not signed in then see the Benchpress Scheduler product page at {0}, with a Sign in link. Off: they see the sign-in page. Signed-in people always open Scheduler.', [siteAddress])"
              data-testid="sw-product"
              @update:model-value="(on: boolean) => flip('show_product_page', on)"
            />
            <p class="text-sm text-ink-2" :class="switchNote ? '' : 'sr-only'" role="status" data-testid="switch-saved">{{ switchNote }}</p>
            <p v-if="switchError" role="alert" class="text-sm font-medium text-danger" data-testid="switch-error">{{ switchError }}</p>
          </div>
        </UiPanel>

        <UiPanel :title="__('Scheduler admins')" data-testid="admins-panel">
          <div class="grid gap-5">
            <p class="text-sm text-ink-2">
              {{ __('Scheduler admins run the workspace: branding, people, teams, event types and assignment rules. They never see this section.') }}
            </p>
            <p v-if="!admins.length" class="text-sm text-ink" data-testid="admins-empty">{{ __('No Scheduler admin yet. Add the first one below.') }}</p>
            <ul v-else class="-my-2.5 divide-y divide-line" data-testid="admins-list">
              <li v-for="a in admins" :key="a.user" class="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5" :data-testid="'admin-' + a.user">
                <div class="min-w-0 flex-[1_1_14rem] text-sm">
                  <p class="truncate font-medium text-ink">
                    {{ a.full_name }}<span v-if="a.is_you" class="ms-1 font-normal text-ink-2">{{ __('(you)') }}</span>
                  </p>
                  <p class="truncate text-ink-2">{{ a.email }}</p>
                </div>
                <UiBadge v-if="a.is_host" tone="neutral" :label="__('Also a host')" />
                <UiBadge v-if="!a.signed_in" tone="warning" :label="__('Not signed in yet')" />
                <UiButton size="sm" variant="quiet" :label="__('Remove')" :aria-label="__('Remove {0} as Scheduler admin', [a.full_name])" :data-testid="'admin-remove-' + a.user" @click="removing = a" />
              </li>
            </ul>

            <UiForm :errors="addErrors" :summary="false" class="grid gap-4 border-t border-line pt-5" autocomplete="off" data-testid="admin-add-form" @submit="addAdmin">
              <h3 class="text-sm font-semibold text-ink">{{ __('Add a Scheduler admin') }}</h3>
              <div class="grid gap-4 sm:grid-cols-2">
                <UiInput v-model="newEmail" name="email" type="email" :label="__('Email address')" spellcheck="false" data-testid="admin-add-email" />
                <UiInput
                  v-model="newName"
                  name="full_name"
                  :label="__('Full name')"
                  optional
                  :help="__('Needed only for someone who has no account yet.')"
                  data-testid="admin-add-name"
                />
              </div>
              <div class="flex flex-wrap items-center gap-3">
                <UiButton type="submit" :label="__('Add admin')" :loading="adding" data-testid="admin-add" />
                <p v-if="addNote" role="status" class="text-sm text-ink-2" data-testid="admin-added">{{ addNote }}</p>
              </div>
            </UiForm>
          </div>
        </UiPanel>
      </div>
    </UiDataState>

    <UiAlertDialog
      v-model:open="offOpen"
      :title="__('Turn off the bot check?')"
      :description="__('Both keys are removed. Booking pages then rely on the rate limits and the hidden form field only.')"
      :confirm-label="__('Turn off')"
      :cancel-label="__('Keep it on')"
      :loading="saving && offOpen"
      confirm-testid="bot-check-off-confirm"
      data-testid="bot-check-off-dialog"
      @confirm="turnOff"
    />
    <UiAlertDialog
      v-model:open="removeOpen"
      :title="__('Remove {0} as Scheduler admin?', [removing?.full_name || ''])"
      :description="__('They can no longer change workspace settings. Their account, host profile and bookings stay.')"
      :confirm-label="__('Remove')"
      :cancel-label="__('Keep')"
      :loading="removeBusy"
      confirm-testid="admin-remove-confirm"
      data-testid="admin-remove-dialog"
      @confirm="confirmRemove"
    >
      <p v-if="removeError" role="alert" class="text-sm font-medium text-danger">{{ removeError }}</p>
    </UiAlertDialog>
  </div>
</template>
