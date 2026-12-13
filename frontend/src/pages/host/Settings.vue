<script setup lang="ts">
// Settings (ux spec 44 section 6.11; plan 40 S-13): my profile (photo, name, booking link, bio), time zone and time
// format, my calendars and my mailbox. One column. Profile and Time are one UiForm saved by "Save" under both panels
// (47 host 8, 48 M14: not inside the Time panel, where it read as saving Time only; Workspace and Branding put Save
// below their cards the same way); "Saved" shows beside it (settings-saved) until the next edit, then "Unsaved changes" (no toast, section
// 10). Errors show by their field (UiForm), typed values stay. The calendar and mailbox rows show the state the API
// reports (never a made-up "connected"); connecting happens on Integrations.
// An admin with no host profile (for example the site's Administrator) edits their own account here (AccountForm: photo,
// name, time zone; owner, 12 Dec 2026), with one short line under it about taking bookings: Make me a host (not for
// Administrator) or Open People.
// The six states go through UiDataState.
import { settingsTo } from '@/lib/settingsLink'
import { computed, onMounted, ref, watch } from 'vue'
import { createResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import ProfileForm, { type ProfileData } from '@/components/host/ProfileForm.vue'
import AccountForm from '@/components/host/AccountForm.vue'
import CalendarSelect from '@/components/host/integrations/CalendarSelect.vue'
import MailLine from '@/components/host/integrations/MailLine.vue'
import { badgeOf, type MailState } from '@/components/host/integrations/state'
import {
  UiBadge,
  UiButton,
  UiCombobox,
  UiDataState,
  UiForm,
  UiLink,
  UiPanel,
  UiRadioGroup,
  UiSkeleton,
  UiVisuallyHidden,
  stateOf,
} from '@/components/ui'
import { __ } from '@/i18n'
import { api, ApiError } from '@/api'
import { errorMessage } from '@/lib/errors'
import { getMyHost } from '@/lib/myHost'
import { toast } from '@/lib/toast'
import { zoneOptions } from '@/lib/zones'
import { isAdmin, session } from '@/stores/session'

interface Profile extends ProfileData {
  timezone: string
  time_format: string
}
/** The person's own Scheduler Host, read and saved through frappe.client. Who they are and whether they take bookings
 * (user, is_active) are an admin's to change, so they are neither read here nor sent. */
const HOST = 'Scheduler Host'
const hostValues = createResource<(Profile & { name: string }) | null>({ url: 'frappe.client.get_value', method: 'GET' })
const setHost = createResource<Profile>({ url: 'frappe.client.set_value' })
const hostName = ref('')
interface Card {
  provider: string
  scope?: string
  parts: string[]
  state: string
  account_label: string
  reason: string
  calendars?: { id: string; name: string; check_conflicts: number | boolean; is_destination: number | boolean }[]
}

const loading = ref(true)
const loadError = ref<unknown>(null)
const form = ref<Profile | null>(null)
const loaded = ref<Profile | null>(null)
const formErrors = ref<Record<string, string>>({})
const saveError = ref<unknown>(null)
const saving = ref(false)
const status = ref<'idle' | 'saved' | 'error'>('idle')
const allCards = ref<Card[]>([])
const cards = ref<Card[]>([])
const mail = ref<MailState | null>(null)
const intError = ref<unknown>(null)
const intLoading = ref(false)

// The server stores '12 h' / '24 h'; the choice uses '12h' / '24h' (the server accepts both on save).
const fmt = (v?: string) => ((v || '').replace(/\s/g, '') === '24h' ? '24h' : '12h')

const admin = isAdmin()
const noHost = !session.host && admin
const canBecomeHost = noHost && session.user !== 'Administrator'
const becoming = ref(false)
const state = computed(() => stateOf({ loading: loading.value, data: form.value, error: loadError.value }))

async function makeMeHost() {
  becoming.value = true
  try {
    await api.post('admin.make_me_host', {})
    window.location.reload() // the page boot carries the new host profile; it opens on the profile form
  } catch (e) {
    toast.error(errorMessage(e))
    becoming.value = false
  }
}

async function loadCards() {
  intLoading.value = true
  try {
    const r = await api.get<{ cards: Card[]; mail: MailState }>('integrations.get_cards')
    allCards.value = r?.cards || []
    // Only the person's own calendars: an admin also gets the workspace cards of the same services (the keys),
    // which are not calendars of theirs and would list each service twice.
    cards.value = allCards.value.filter((c) => c.parts.includes('calendar') && (c.scope || 'host') === 'host')
    mail.value = r?.mail || null
    intError.value = null
  } catch (e) {
    intError.value = e
  } finally {
    intLoading.value = false
  }
}

async function load() {
  if (noHost) {
    loading.value = false
    return
  }
  loading.value = true
  loadError.value = null
  try {
    const mine = await getMyHost()
    const p = mine ? await hostValues.fetch({ doctype: HOST, filters: { name: mine }, fieldname: ['name', ...EDITED] }) : null
    if (!p?.name) throw Object.assign(new Error(__('You do not have a host profile yet. Ask an admin to invite you as a host.')), { status: 404 })
    hostName.value = p.name
    form.value = Object.assign({ display_name: '', slug: '', photo: '', bio: '', timezone: 'UTC' }, p, { time_format: fmt(p?.time_format) })
    loaded.value = { ...form.value }
    status.value = 'idle'
  } catch (e) {
    loadError.value = e
  } finally {
    loading.value = false
  }
  await loadCards()
}
onMounted(load)

const EDITED: (keyof Profile)[] = ['display_name', 'slug', 'photo', 'bio', 'timezone', 'time_format']
const dirty = computed(() => !!form.value && !!loaded.value && EDITED.some((k) => String(form.value![k] ?? '') !== String(loaded.value![k] ?? '')))
watch(
  form,
  () => {
    if (status.value !== 'idle' && dirty.value) status.value = 'idle'
  },
  { deep: true },
)
const hasFieldErrors = computed(() => Object.keys(formErrors.value).length > 0)

async function save() {
  if (!form.value) return
  saveError.value = null
  const errs: Record<string, string> = {}
  if (!form.value.display_name.trim()) errs.display_name = __('Enter your name.')
  if (!/^[a-z0-9][a-z0-9-]{1,48}[a-z0-9]$/.test(form.value.slug)) errs.slug = __('Use 3 to 50 lower-case letters, numbers and hyphens, not starting or ending with a hyphen.')
  formErrors.value = errs
  if (Object.keys(errs).length) {
    status.value = 'error'
    return
  }
  saving.value = true
  try {
    const values = Object.fromEntries(EDITED.map((key) => [key, form.value![key]]))
    const saved = await setHost.submit({ doctype: HOST, name: hostName.value, fieldname: values })
    form.value = { ...form.value, ...saved, time_format: fmt(saved?.time_format) }
    loaded.value = { ...form.value }
    status.value = 'saved'
  } catch (e: any) {
    const msg = errorMessage(e)
    const fields = e instanceof ApiError ? e.data?.fields : null
    if (fields && typeof fields === 'object' && !Array.isArray(fields)) formErrors.value = Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, String(v)]))
    else if (Array.isArray(fields) && fields.length) saveError.value = e
    else if (/slug|link|taken|reserved/i.test(msg)) formErrors.value = { slug: msg }
    else saveError.value = e
    status.value = 'error'
  } finally {
    saving.value = false
  }
}
const notSaved = computed(() =>
  hasFieldErrors.value || (saveError.value instanceof ApiError && Array.isArray(saveError.value.data?.fields) && saveError.value.data.fields.length)
    ? __('Not saved. Fix the fields marked above.')
    : __('Not saved. {0}', [errorMessage(saveError.value)]),
)

const formatOptions = computed(() => [
  { value: '12h', label: __('12 hour') },
  { value: '24h', label: __('24 hour') },
])
const PROVIDER = { google: 'Google Calendar', zoho: 'Zoho Calendar' } as Record<string, string>
function calState(s: string): { label: string; tone: string } {
  if (s === 'not_configured') return { label: __('Not set up yet'), tone: 'neutral' }
  return badgeOf(s)
}
const googleReady = computed(() => allCards.value.some((c) => c.provider === 'google' && c.state !== 'not_configured'))
</script>

<template>
  <div data-testid="page-settings">
    <PageHeader :title="__('Profile')" :subtitle="__('Your profile and preferences')" />

    <div v-if="noHost" class="grid gap-6">
      <AccountForm />
      <section class="flex max-w-[45rem] flex-wrap items-center gap-x-4 gap-y-3 border-t border-line pt-5 text-sm" data-testid="settings-no-host">
        <div class="min-w-0 flex-[1_1_20rem]">
          <h2 class="font-semibold text-ink">{{ __('Taking bookings') }}</h2>
          <p v-if="canBecomeHost" class="mt-1 text-ink-2">{{ __('You do not take bookings with this account yet. Make yourself a host to get a booking link, hours and calendars.') }}</p>
          <p v-else class="mt-1 text-ink-2">{{ __('You do not take bookings with this account. To take bookings, invite yourself from People with your own email address and sign in as that person.') }}</p>
        </div>
        <div class="flex flex-wrap gap-2">
          <UiButton v-if="canBecomeHost" :label="__('Make me a host')" :loading="becoming" data-testid="make-me-host" @click="makeMeHost" />
          <UiButton v-else :to="settingsTo('people')" :label="__('Open People')" data-testid="settings-no-host-people" />
        </div>
      </section>
    </div>

    <UiDataState
      v-else
      :state="state"
      :label="__('Your settings')"
      :forbidden-text="__('Your role cannot change these settings. Ask a Scheduler admin in your workspace for access.')"
      data-testid="settings-state"
      @retry="load"
    >
      <template #loading>
        <UiVisuallyHidden>{{ __('Loading {0}', [__('Settings')]) }}</UiVisuallyHidden>
        <div class="grid max-w-[45rem] gap-6" aria-hidden="true">
          <UiSkeleton :rows="4" height="h-14" :delay="1000" :announce="false" />
          <UiSkeleton :rows="1" height="h-28" :delay="1000" :announce="false" />
        </div>
      </template>

      <div v-if="form" class="grid max-w-[45rem] gap-6">
        <UiForm :summary="false" :errors="formErrors" :server-error="saveError" class="grid gap-6" data-testid="settings-form" @submit="save">
          <UiPanel :title="__('Profile')">
            <ProfileForm :model-value="form" :saved-photo="loaded?.photo" @update:model-value="(v: ProfileData) => form && (form = { ...form, ...v })" />
          </UiPanel>

          <UiPanel :title="__('Time')">
            <div class="grid gap-5 sm:grid-cols-2">
              <UiCombobox
                :model-value="form.timezone"
                :options="zoneOptions(form.timezone)"
                :label="__('Time zone')"
                :clearable="false"
                data-testid="f-timezone"
                @update:model-value="(v) => v && form && (form.timezone = String(v))"
              />
              <UiRadioGroup
                :model-value="form.time_format"
                :options="formatOptions"
                :label="__('Time format')"
                orientation="horizontal"
                name="time_format"
                data-testid="f-time-format"
                @update:model-value="(v: string) => form && (form.time_format = v)"
              />
            </div>
          </UiPanel>

          <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
            <UiButton type="submit" variant="primary" :label="__('Save')" :loading="saving" data-testid="save-settings" />
            <p role="status" aria-live="polite" class="min-w-0 text-sm" data-testid="settings-status">
              <span v-if="saving" class="sr-only">{{ __('Saving') }}</span>
              <span v-else-if="status === 'saved'" class="inline-flex items-center gap-1.5 text-ink-2" data-testid="settings-saved"
                ><span class="lucide-check size-4 shrink-0 text-ok" aria-hidden="true"></span>{{ __('Saved') }}</span
              >
              <span v-else-if="status === 'error'" class="inline-flex items-start gap-1.5 font-medium text-danger" data-testid="settings-not-saved"
                ><span class="lucide-circle-alert mt-0.5 size-4 shrink-0" aria-hidden="true"></span>{{ notSaved }}</span
              >
              <span v-else-if="dirty" class="text-ink-2" data-testid="settings-unsaved">{{ __('Unsaved changes') }}</span>
            </p>
          </div>
        </UiForm>

        <UiPanel :title="__('My calendars')" :subtitle="__('Busy times here block your booking page')">
          <div v-if="intError" role="alert" class="grid justify-items-start gap-2" data-testid="calendars-error">
            <p class="text-sm text-ink">{{ __('Your calendars did not load.') }}</p>
            <UiButton size="sm" :label="__('Try again')" :loading="intLoading" @click="loadCards" />
          </div>
          <p v-else-if="!cards.length" class="text-sm text-ink-2" data-testid="no-calendars">{{ __('No calendar service is available yet.') }}</p>
          <ul v-else class="-my-3 divide-y divide-line" data-testid="my-calendars">
            <li v-for="c in cards" :key="c.provider" class="flex flex-wrap items-center gap-3 py-3" :data-testid="'cal-' + c.provider">
              <span class="lucide-calendar size-5 shrink-0 text-ink-2" aria-hidden="true"></span>
              <div class="min-w-0 flex-1">
                <p class="font-medium text-ink">{{ PROVIDER[c.provider] || c.provider }}</p>
                <p v-if="c.account_label || c.reason" class="break-words text-sm text-ink-2">{{ c.account_label || c.reason }}</p>
              </div>
              <UiBadge :tone="calState(c.state).tone" :label="calState(c.state).label" />
              <CalendarSelect
                v-if="c.state === 'connected' && c.calendars?.length"
                class="w-full"
                :provider="c.provider"
                :calendars="c.calendars"
                @saved="(card: Card) => (cards = cards.map((x) => (x.provider === card.provider ? { ...x, ...card } : x)))"
              />
            </li>
          </ul>
          <p class="mt-4 text-sm"><UiLink :to="settingsTo('integrations')" standalone data-testid="goto-integrations">{{ __('Manage connections') }}</UiLink></p>
        </UiPanel>

        <UiPanel :title="__('My mailbox')" :subtitle="__('Where booking emails come from')">
          <p v-if="intError" class="text-sm text-ink-2" data-testid="mailbox-error">{{ __('Your mailbox did not load.') }}</p>
          <MailLine
            v-else-if="mail"
            :mail="mail"
            :google-ready="googleReady"
            :waiting="!admin"
            :show-heading="false"
            :divided="false"
            @changed="(m: MailState) => (mail = m)"
          />
          <p v-else class="text-sm text-ink-2">{{ __('Not available.') }}</p>
        </UiPanel>
      </div>
    </UiDataState>
  </div>
</template>
