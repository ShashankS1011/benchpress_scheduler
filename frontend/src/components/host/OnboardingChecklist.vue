<script setup lang="ts">
// "Get ready" (44-ux-spec.md section 2.4; design notes 4.2): the host's own first steps, on UiStepper. Shown until
// every step is done; then a one-line "You are all set" note with Dismiss (remembered in this browser). Steps come
// from get_dashboard.checklist ({key, done}). The first step that is not done has its action as a secondary button;
// later ones a quiet button. `copyLabel` lets the page show the Copy link result on the button ("Link copied").
// The page announces it in its own live region (Dashboard `copy-live`); the button is not live (T-38 apg-dialog).
// An admin with no host profile (for example the site's Administrator) has no steps: the server returns none. Rather
// than an empty space, they get a note saying why, with People to invite the hosts and Make me a host in Settings
// (PR #2 and PR #5).
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { UiButton, UiStepper } from '@/components/ui'
import type { UiStep } from '@/components/ui/UiStepper.vue'
import { __ } from '@/i18n'
import { session } from '@/stores/session'

const props = defineProps<{
  items: { key: string; done: boolean }[]
  quiet?: boolean
  noHost?: boolean
  admin?: boolean
  /** The Copy link button's words after a copy, e.g. "Link copied"; empty for the default. */
  copyLabel?: string
}>()
const emit = defineEmits<{ 'copy-link': [] }>()
const router = useRouter()

const STEPS: Record<string, { label: string; to?: string; open?: string; action?: 'copy' }> = {
  profile: { label: 'Set up your profile', to: '/settings', open: 'Open Settings' },
  availability: { label: 'Set your weekly hours', to: '/availability', open: 'Open Availability' },
  calendar: { label: 'Connect your Google Calendar', to: '/integrations', open: 'Open Integrations' },
  event_type: { label: 'Create an event type', to: '/event-types', open: 'Open Event types' },
  share: { label: 'Share your link', action: 'copy' },
}
const alias: Record<string, string> = { hours: 'availability', link: 'share', share_link: 'share', integration: 'calendar', connect_calendar: 'calendar' }

const rows = computed(() =>
  props.items.map((i) => {
    const s = STEPS[alias[i.key] || i.key] || { label: i.key.replace(/_/g, ' '), to: '/' }
    return { key: i.key, done: i.done, ...s }
  }),
)
type Row = (typeof rows.value)[number]
const allDone = computed(() => rows.value.length > 0 && rows.value.every((r) => r.done))
const doneCount = computed(() => rows.value.filter((r) => r.done).length)
const firstTodo = computed(() => rows.value.find((r) => !r.done)?.key)
const todo = computed(() => rows.value.filter((r) => !r.done))

const steps = computed<UiStep[]>(() =>
  rows.value.map((r) => ({
    key: r.key,
    title: __(r.label),
    state: r.done ? 'done' : r.key === firstTodo.value ? 'current' : 'waiting',
    stateLabel: r.done ? undefined : __('To do'),
    testid: 'step-' + r.key,
    dataState: r.done ? 'done' : 'todo',
  })),
)

const KEY = 'sched.checklist.dismissed.' + session.user
const NO_HOST_KEY = 'sched.checklist.nohost.dismissed.' + session.user
const dismissed = ref(false)
const noHostDismissed = ref(false)
try {
  dismissed.value = localStorage.getItem(KEY) === '1'
  noHostDismissed.value = localStorage.getItem(NO_HOST_KEY) === '1'
} catch {
  // storage blocked
}
function remember(key: string) {
  try {
    localStorage.setItem(key, '1')
  } catch {
    // storage blocked
  }
}
function dismiss() {
  dismissed.value = true
  remember(KEY)
}
function dismissNoHost() {
  noHostDismissed.value = true
  remember(NO_HOST_KEY)
}
const showNoHost = computed(() => !!props.noHost && !!props.admin && props.items.length === 0 && !noHostDismissed.value)
function go(r: Row) {
  if (r.action === 'copy') emit('copy-link')
  else if (r.to) router.push(r.to)
}
const actionLabel = (r: Row) => (r.action === 'copy' ? props.copyLabel || __('Copy link') : __(r.open || 'Open'))
</script>

<template>
  <section
    v-if="showNoHost"
    class="rounded-surface border border-line bg-paper-2 p-4 sm:p-5"
    aria-labelledby="checklist-no-host-title"
    data-testid="checklist-no-host"
  >
    <h2 id="checklist-no-host-title" class="flex items-center gap-2 text-md font-semibold text-ink">
      <span class="lucide-info size-4 shrink-0 text-ink-2" aria-hidden="true"></span>{{ __('You do not take bookings with this account') }}
    </h2>
    <p class="mt-1 max-w-[40rem] text-sm text-ink-2">
      {{ __('{0} has no host profile, so the Get ready list does not show here.', [session.fullName || session.user]) }}
      {{ __('Invite the people who take bookings from People; each of them sees the list when they sign in. To take bookings yourself, use Make me a host in Settings.') }}
    </p>
    <div class="mt-3 flex flex-wrap gap-2">
      <UiButton variant="secondary" :label="__('Open People')" data-testid="checklist-no-host-open" @click="router.push('/people')" />
      <UiButton variant="quiet" :label="__('Dismiss')" data-testid="checklist-no-host-dismiss" @click="dismissNoHost" />
    </div>
  </section>
  <div v-else-if="allDone && (dismissed || quiet)" class="hidden" data-testid="checklist-dismissed"></div>
  <div
    v-else-if="allDone"
    class="flex flex-wrap items-center gap-3 rounded-surface border border-line bg-paper-2 px-4 py-3 text-sm text-ink"
    data-testid="checklist-done"
  >
    <span class="lucide-circle-check size-4 shrink-0 text-ok" aria-hidden="true"></span>
    <strong class="flex-1 font-semibold">{{ __('You are all set') }}</strong>
    <UiButton variant="quiet" size="sm" :label="__('Dismiss')" data-testid="checklist-dismiss" @click="dismiss" />
  </div>
  <section
    v-else-if="rows.length"
    class="rounded-surface border border-line bg-paper-2 p-4 sm:p-5"
    aria-labelledby="checklist-title"
    data-testid="checklist"
  >
    <div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
      <h2 id="checklist-title" class="text-md font-semibold text-ink">{{ __('Get ready') }}</h2>
      <p class="text-sm tabular-nums text-ink-2" data-testid="checklist-progress">{{ __('{0} of {1} done', [doneCount, rows.length]) }}</p>
    </div>
    <UiStepper class="mt-2" :steps="steps" labelledby="checklist-title" title-as="p">
      <template v-for="r in todo" #[`action-${r.key}`]>
        <UiButton
          :variant="r.key === firstTodo ? 'secondary' : 'quiet'"
          size="sm"
          :icon="r.action === 'copy' ? 'lucide-copy' : undefined"
          :class="r.key === firstTodo ? '' : '-ms-3'"
          :label="actionLabel(r)"
          :data-testid="'step-action-' + r.key"
          @click="go(r)"
        />
      </template>
    </UiStepper>
  </section>
</template>
