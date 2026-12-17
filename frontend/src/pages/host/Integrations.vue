<script setup lang="ts">
// Integrations (ux spec 44 section 6.9; plan 40 S-11). Cards come from integrations.get_cards; the badge word comes
// only from the card's `state` (state.ts), and "Connected" only for state `connected`.
//  - "Your own accounts": every signed-in host's own Google calendar card and the booking email line.
//  - "Workspace" (admins): the workspace Google and Jitsi cards, Webhooks, Health and the Activity log.
// Admin first (ADM-04 as changed by D-30, D-06): a host whose Google keys are missing reads "Waiting for your
// admin" on that card, with the waiting line and what to ask for (ux spec 44 section 3.5), no admin's name and no
// button that would fail; the setup store's `calendar_keys` (stores/setup.ts) says the same. The key
// forms are for System Managers only (KeysDialog); a Scheduler Admin who is not one reads that a System Manager adds
// the keys and gets "Copy request". The server checks every role again.
// Disconnect asks through UiAlertDialog (section 9, row 8). No success toast (section 10): the card shows the result.
// The six states go through UiDataState (loading: two card outlines per section after a second).
// Short cards (owner, 11 Dec 2026): each card shows its name, badge, one line and buttons, and all cards in a row have
// the same height. Longer settings open in a dialog: "Add keys" / "Replace keys" (KeysDialog, which also carries the
// provider's "not yet tested with a real account" note) and "Manage webhooks" / "Set up webhooks" (WebhooksDialog).
import { settingsTo } from '@/lib/settingsLink'
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { __ } from '@/i18n'
import { UiAlertDialog, UiButton, UiDataState, UiEmptyState, UiSkeleton, UiTooltip, UiVisuallyHidden, stateOf } from '@/components/ui'
import PageHeader from '@/components/common/PageHeader.vue'
import { api } from '@/api'
import { errorMessage } from '@/lib/errors'
import { toast } from '@/lib/toast'
import { isAdmin, isSystemManager, session } from '@/stores/session'
import { isWaitingOn, loadSetup } from '@/stores/setup'
import { connection } from '@/stores/ui'
import CalendarSelect from '@/components/host/integrations/CalendarSelect.vue'
import IntegrationCard from '@/components/host/integrations/IntegrationCard.vue'
import KeysDialog from '@/components/host/integrations/KeysDialog.vue'
import KeysRequest from '@/components/host/integrations/KeysRequest.vue'
import MailLine from '@/components/host/integrations/MailLine.vue'
import WebhooksDialog from '@/components/host/integrations/WebhooksDialog.vue'
import HealthPanel from '@/components/host/integrations/HealthPanel.vue'
import {
  PROVIDER_NAME,
  STAFF_SIGN_IN_KEYS_LINE,
  connectLine,
  plainBadge,
  plainLine,
  waitingLines,
  type Card,
  type MailState,
} from '@/components/host/integrations/state'
import type { Webhook } from '@/components/host/integrations/WebhookDialog.vue'

interface CardsData {
  cards: Card[]
  mail: MailState
}

const route = useRoute()
const router = useRouter()
const admin = computed(() => isAdmin())
const staff = computed(() => isSystemManager())
const keyed = (c: Card) => c.provider === 'google'
const data = ref<CardsData | null>(null)
const loading = ref(true)
const error = ref<unknown>(null)
const busy = ref<string | null>(null)
const webhookCount = ref<number | null>(null)
// Paused webhooks: the badge must not read "None yet" while one is listed (T-35).
const webhookPaused = ref(0)
const state = computed(() => stateOf({ loading: loading.value, data: data.value, error: error.value }, (d) => !d.cards.length))
const stateTestid = computed(() => (state.value === 'ready' ? 'integrations' : 'integrations-' + state.value))

async function load() {
  loading.value = true
  error.value = null
  try {
    data.value = await api.get<CardsData>('integrations.get_cards')
  } catch (e) {
    error.value = e
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  // Back from a provider sign-in: finish the Gmail link when asked, then clean the address.
  if (route.query.gmail) {
    try {
      const m = await api.post<MailState>('integrations.finish_gmail_connect', {})
      if (data.value) data.value.mail = m
    } catch (e) {
      toast.error(errorMessage(e))
    }
  }
  // The server sends oauth=failed (api/oauth.py). The text is fixed: a crafted link must not put its own words in a
  // trusted toast (SEC-12), so nothing from the address is shown.
  if (route.query.oauth === 'failed') toast.error(__('The sign-in did not finish.'))
  // The sign-in flags leave the address; `settings` stays, as the page sits in the Settings dialog.
  if (route.query.gmail || route.query.oauth) {
    router.replace({ path: route.path, query: route.query.settings !== undefined ? { settings: route.query.settings } : {} })
  }
  void loadSetup()
  await load()
  void loadWebhookCounts()
})

// The webhook list lives in a dialog now, so the page reads the counts for the card's badge itself; the panel sends
// fresh counts while the dialog is open. A failure leaves the badge at "None yet": the dialog shows the error.
async function loadWebhookCounts() {
  if (!admin.value) return
  try {
    const hooks = (await api.get<Webhook[]>('integrations.list_webhooks')) || []
    webhookCount.value = hooks.filter((h) => h.is_active).length
    webhookPaused.value = hooks.filter((h) => !h.is_active).length
  } catch {
    // The dialog's own error state says what went wrong.
  }
}

const scopeOf = (c: Card) => c.scope || (admin.value ? 'workspace' : 'host')
// Admin: workspace cards (Google keys, Jitsi, Webhooks). Everyone with a host profile: own cards.
const workspaceCards = computed(() => (admin.value ? (data.value?.cards || []).filter((c) => scopeOf(c) !== 'host') : []))
const ownCards = computed(() => (data.value?.cards || []).filter((c) => scopeOf(c) === 'host' && c.provider !== 'webhooks'))
const googleReady = computed(() => (data.value?.cards || []).some((c) => c.provider === 'google' && c.state !== 'not_configured'))
const showMail = computed(() => !!data.value?.mail && (!admin.value || !!session.host))

const canLink = (c: Card) => ['not_connected', 'needs_reauth'].includes(c.state)
const linked = (c: Card) => c.state === 'connected' || c.state === 'error'
/** A host's own Google card while the keys are missing: "Waiting for your admin" (ux spec 44 section 3.5), either
 * from the card's own `not_configured` or from the setup store's `calendar_keys`. */
const waiting = (c: Card) =>
  !admin.value && keyed(c) && (c.state === 'not_configured' || (isWaitingOn('calendar_keys') && !canLink(c) && !linked(c)))

function webhookBadge(c: Card) {
  if (!webhookCount.value && webhookPaused.value) return { label: __('{0} paused', [webhookPaused.value]), tone: 'warning' }
  if (c.state === 'not_configured' || !webhookCount.value) return { label: __('None yet'), tone: 'neutral' }
  return { label: __('{0} active', [webhookCount.value]), tone: 'success' }
}
function webhookLine() {
  if (webhookCount.value) return __('Signed requests are sent for every booking, reschedule and cancel.')
  return webhookPaused.value ? __('A paused webhook gets nothing. Turn it back on with Edit.') : __('Add an address to receive booking events.')
}

/** Badge and line of a workspace card (admins). */
function workspaceBadge(c: Card) {
  if (c.provider === 'webhooks') return webhookBadge(c)
  if (keyed(c) && !staff.value) return plainBadge(c)
  return undefined
}
function workspaceLine(c: Card) {
  if (c.provider === 'webhooks') return webhookLine()
  if (keyed(c) && staff.value && c.state === 'not_configured' && c.sign_in_client_id) return __(STAFF_SIGN_IN_KEYS_LINE)
  if (keyed(c) && (!staff.value || c.state === 'not_connected')) return plainLine(c)
  return undefined
}
/** Badge and line of an own card. */
function ownBadge(c: Card) {
  return waiting(c) ? { label: waitingLines().label, tone: 'neutral' } : undefined
}
// An admin's own Google card while the keys are missing points once to the Workspace card below, where the
// keys go (48 M8): the badge and that card say the rest, so the line does not repeat "not set up".
function ownLine(c: Card) {
  if (waiting(c)) return ''
  if (admin.value && keyed(c) && c.state === 'not_configured') return __('The keys are added under Workspace below. Then you connect your own calendar here.')
  if (keyed(c) && c.state === 'not_connected') return connectLine(c)
  return undefined
}
const connectLabel = (c: Card) =>
  c.state === 'needs_reauth' ? __('Sign in again') : __('Connect {0} Calendar', [PROVIDER_NAME[c.provider] || c.provider])

function replace(card: Card) {
  if (!data.value) return
  data.value.cards = data.value.cards.map((c) => (c.provider === card.provider && scopeOf(c) === scopeOf(card) ? { ...card, scope: c.scope } : c))
}

async function connect(c: Card) {
  busy.value = c.provider + scopeOf(c)
  try {
    const r = await api.post<{ url: string }>('integrations.begin_oauth', { provider: c.provider, scope: scopeOf(c) })
    if (r?.url) window.location.href = r.url
    else busy.value = null
  } catch (e) {
    toast.error(errorMessage(e))
    busy.value = null
  }
}
async function test(c: Card) {
  busy.value = c.provider + scopeOf(c)
  try {
    // The card shows the result: "Checked {time}." when it passes, "Problem" with the reason when it does not.
    replace(await api.post<Card>('integrations.test_connection', { provider: c.provider, scope: scopeOf(c) }))
  } catch (e) {
    toast.error(__('Test failed: {0}', [errorMessage(e)]))
  } finally {
    busy.value = null
  }
}

// Disconnect: asked first (section 9, row 8). The error stays inside the dialog; on success the card reads Not connected.
const disconnecting = ref<Card | null>(null)
const disconnectOpen = ref(false)
const disconnectError = ref('')
const disconnectName = computed(() => (disconnecting.value ? PROVIDER_NAME[disconnecting.value.provider] || disconnecting.value.provider : ''))
function askDisconnect(c: Card) {
  disconnecting.value = c
  disconnectError.value = ''
  disconnectOpen.value = true
}
async function confirmDisconnect() {
  const c = disconnecting.value
  if (!c) return
  busy.value = c.provider + scopeOf(c)
  disconnectError.value = ''
  try {
    replace(await api.post<Card>('integrations.disconnect', { provider: c.provider, scope: scopeOf(c) }))
    disconnectOpen.value = false
  } catch (e) {
    disconnectError.value = errorMessage(e)
  } finally {
    busy.value = null
  }
}

// The key dialog (System Managers only).
const keysCard = ref<Card | null>(null)
const keysOpen = ref(false)
function openKeys(c: Card) {
  keysCard.value = c
  keysOpen.value = true
}
// The webhook dialog (admins).
const webhooksOpen = ref(false)
</script>

<template>
  <div data-testid="page-integrations">
    <PageHeader :title="__('Calendars and apps')" :subtitle="__('Calendars, meetings, email and webhooks')" />

    <UiDataState
      :state="state"
      :label="__('Integrations')"
      :forbidden-text="__('Your role cannot see integrations. Ask a Scheduler admin in your workspace for access.')"
      :data-testid="stateTestid"
      @retry="load"
    >
      <template #loading>
        <UiVisuallyHidden>{{ __('Loading {0}', [__('Integrations')]) }}</UiVisuallyHidden>
        <div class="grid gap-8" aria-hidden="true">
          <div v-for="n in admin ? 2 : 1" :key="n" class="grid gap-6 sm:grid-cols-2">
            <UiSkeleton :rows="1" height="h-44" :delay="1000" :announce="false" />
            <UiSkeleton :rows="1" height="h-44" :delay="1000" :announce="false" />
          </div>
        </div>
      </template>
      <template #empty>
        <UiEmptyState :panel="false" icon="lucide-plug" :title="__('Nothing to set up yet')">
          {{ __('Calendars and video meetings appear here once the workspace has keys.') }}
        </UiEmptyState>
        <div
          v-if="!admin && isWaitingOn('calendar_keys')"
          role="status"
          class="mx-auto flex max-w-xl items-start gap-3 rounded-surface bg-sunk p-4 text-sm text-ink"
          data-testid="waiting-admin-calendar_keys"
        >
          <span class="lucide-hourglass mt-0.5 size-4 shrink-0 text-ink-2" aria-hidden="true"></span>
          <div class="min-w-0 flex-1">
            <p class="font-semibold">{{ __('Waiting for your admin') }}</p>
            <p>{{ __('Waiting for a Scheduler admin in your workspace to add the Google keys.') }}</p>
            <p class="mt-1 text-ink-2">{{ __('What to ask for: the Google keys, so you can connect your calendar.') }}</p>
          </div>
        </div>
      </template>

      <div v-if="data" class="grid gap-10">
        <!-- 1. Your own accounts -->
        <section v-if="ownCards.length" class="grid gap-4" aria-labelledby="own-title">
          <h2 id="own-title" class="text-md font-semibold text-ink">{{ __('Your own accounts') }}</h2>
          <div class="grid grid-cols-[repeat(auto-fill,minmax(min(20rem,100%),1fr))] gap-6" data-testid="own-cards">
            <IntegrationCard v-for="c in ownCards" :key="c.provider + 'h'" :card="c" :is-admin="false" :badge-override="ownBadge(c)" :line-override="ownLine(c)">
              <div
                v-if="waiting(c)"
                role="status"
                class="flex items-start gap-3 rounded-surface bg-sunk p-4 text-sm text-ink"
                data-testid="waiting-admin-calendar_keys"
              >
                <span class="lucide-hourglass mt-0.5 size-4 shrink-0 text-ink-2" aria-hidden="true"></span>
                <div class="min-w-0 flex-1">
                  <p>{{ waitingLines().line }}</p>
                  <p class="mt-1 text-ink-2">{{ waitingLines().ask }}</p>
                </div>
              </div>
              <CalendarSelect v-if="keyed(c) && c.state === 'connected' && c.calendars?.length" :provider="c.provider" :calendars="c.calendars" @saved="replace" />
              <MailLine
                v-if="c.provider === 'google' && showMail"
                :mail="data.mail"
                :google-ready="googleReady"
                :keys-note="c.state !== 'not_configured' && !waiting(c)"
                @changed="(m: MailState) => data && (data.mail = m)" />
              <template v-if="keyed(c) && (canLink(c) || linked(c))" #actions>
                <UiTooltip v-if="canLink(c)" :text="__('You are offline.')" :disabled="!connection.offline">
                  <UiButton
                    variant="primary"
                    :label="connectLabel(c)"
                    :loading="busy === c.provider + 'host'"
                    :disabled="connection.offline"
                    data-testid="connect"
                    @click="connect(c)"
                  />
                </UiTooltip>
                <template v-if="linked(c)">
                  <UiTooltip :text="__('You are offline.')" :disabled="!connection.offline">
                    <UiButton
                      :label="c.state === 'error' ? __('Test again') : __('Test')"
                      :loading="busy === c.provider + 'host' && !disconnectOpen"
                      :disabled="connection.offline"
                      data-testid="test"
                      @click="test(c)"
                    />
                  </UiTooltip>
                  <UiButton variant="danger" :label="__('Disconnect')" data-testid="disconnect" @click="askDisconnect(c)" />
                </template>
              </template>
            </IntegrationCard>
          </div>
        </section>

        <!-- 2. Workspace (admins) -->
        <section v-if="admin" class="grid gap-4" aria-labelledby="workspace-title">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <h2 id="workspace-title" class="text-md font-semibold text-ink">{{ __('Workspace') }}</h2>
            <UiButton :to="settingsTo('activity-log')" icon="lucide-list-checks" :label="__('Activity log')" data-testid="open-log" />
          </div>
          <HealthPanel />
          <div v-if="workspaceCards.length" class="grid gap-6 sm:grid-cols-2" data-testid="workspace-cards">
            <IntegrationCard
              v-for="c in workspaceCards"
              :key="c.provider + 'w'"
              :card="c"
              :is-admin="true"
              :badge-override="workspaceBadge(c)"
              :line-override="workspaceLine(c)"
            >
              <template v-if="c.provider === 'webhooks'" #actions>
                <UiButton
                  :variant="webhookCount || webhookPaused ? 'secondary' : 'primary'"
                  :label="webhookCount || webhookPaused ? __('Manage webhooks') : __('Set up webhooks')"
                  data-testid="webhooks-manage"
                  @click="webhooksOpen = true"
                />
              </template>
              <template v-else-if="keyed(c) && (staff || c.state === 'not_configured')" #actions>
                <KeysRequest v-if="!staff && c.state === 'not_configured'" :provider="c.provider" />
                <UiButton
                  v-if="staff"
                  :variant="c.state === 'not_configured' ? 'primary' : 'secondary'"
                  :label="c.state === 'not_configured' ? __('Add keys') : __('Replace keys')"
                  :data-testid="'keys-open-' + c.provider"
                  @click="openKeys(c)"
                />
              </template>
            </IntegrationCard>
          </div>
        </section>
      </div>
    </UiDataState>

    <KeysDialog v-if="staff" v-model:open="keysOpen" :card="keysCard" @saved="replace" />
    <WebhooksDialog v-if="admin && data" v-model:open="webhooksOpen" @count="(n: number) => (webhookCount = n)" @paused="(n: number) => (webhookPaused = n)" />
    <UiAlertDialog
      v-model:open="disconnectOpen"
      :title="__('Disconnect {0}?', [disconnectName])"
      :description="__('New bookings are no longer added to this calendar, and its busy times are no longer checked. Events already in the calendar stay.')"
      :confirm-label="__('Disconnect')"
      :cancel-label="__('Keep it')"
      :loading="!!busy && disconnectOpen"
      confirm-testid="disconnect-confirm"
      cancel-testid="disconnect-keep"
      data-testid="disconnect-dialog"
      @confirm="confirmDisconnect"
    >
      <p v-if="disconnectError" role="alert" class="text-sm font-medium text-danger" data-testid="disconnect-error">{{ disconnectError }}</p>
    </UiAlertDialog>
  </div>
</template>
