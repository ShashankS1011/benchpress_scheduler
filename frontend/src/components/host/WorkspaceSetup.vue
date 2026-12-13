<script setup lang="ts">
// "Set up the workspace" (44-ux-spec.md sections 3.1 to 3.4; plan 40 S-02, ADM-02). Shown to Scheduler admins only:
// `workspace` from host.get_setup_state (stores/setup.ts) is null for a host. Five steps in the server's order (email,
// integrations, branding, people, teams) on UiStepper, each with its state in words, who does it and at most one
// action; only the first required step that is not done has the primary button. When every required step is done the
// block collapses to one line, "Workspace is ready" with "What hosts do next" (a drawer, not a route), "Show steps"
// and "Hide".
// No person is named here or anywhere in the setup words (plan 40 D-30): "who" is a role.
import { computed, defineAsyncComponent, ref } from 'vue'
import { UiButton, UiCollapsible, UiStepper } from '@/components/ui'
import type { UiStep } from '@/components/ui/UiStepper.vue'
import { __, plural } from '@/i18n'
import { orgName } from '@/stores/branding'
import { session } from '@/stores/session'
import { settingsTo } from '@/lib/settingsLink'
import type { SetupStep, StepKey, WorkspaceState } from '@/stores/setup'

const props = defineProps<{ workspace: WorkspaceState }>()
// Loaded when first needed: the drawer once "What hosts do next" is pressed, the text area only on a blocked clipboard.
const HostsNextDrawer = defineAsyncComponent(() => import('@/components/host/HostsNextDrawer.vue'))
const UiTextarea = defineAsyncComponent(() => import('@/components/ui/UiTextarea.vue'))

/** Settings > Email: the outgoing email account is set up in the app (owner, 12 Dec 2026: no Desk link anywhere). */
const emailSettings = computed(() => settingsTo('email'))

const TITLES: Record<StepKey, () => string> = {
  // UX-R: the same step names as app/README.md and admin-first.md (plan 40 section 6.4).
  email: () => __('Outgoing email account'),
  integrations: () => __('Google keys'),
  branding: () => __('Branding'),
  people: () => __('People'),
  teams: () => __('Teams'),
}

const site = typeof window !== 'undefined' ? window.location.host : ''
const REQUESTS: Partial<Record<StepKey, () => string>> = {
  email: () =>
    __(
      'Our Benchpress Scheduler workspace at {0} needs an outgoing email account. In Benchpress Scheduler, open Settings, Email, add the account and send a test email. Until then no booking confirmations, reminders or invitations are sent.',
      [site],
    ),
  integrations: () =>
    __(
      'Our Benchpress Scheduler workspace at {0} needs Google keys so hosts can connect their calendars. Add the client ID and secret on the Integrations page of Benchpress Scheduler. That page lists the redirect addresses to register with the provider.',
      [site],
    ),
}

const steps = computed(() => props.workspace.steps)
const required = computed(() => steps.value.filter((s) => s.required))
const requiredDone = computed(() => required.value.filter((s) => s.done).length)
/** The first required step that is not done: the only primary action. */
const firstTodo = computed(() => steps.value.find((s) => s.required && !s.done)?.key)

type Kind = 'done' | 'todo' | 'skipped'
const kindOf = (s: SetupStep): Kind => (s.done ? 'done' : s.required ? 'todo' : 'skipped')

const stepperSteps = computed<UiStep[]>(() =>
  steps.value.map((s) => {
    const kind = kindOf(s)
    return {
      key: s.key,
      title: TITLES[s.key](),
      note: s.required ? undefined : __('Optional'),
      state: kind === 'done' ? 'done' : kind === 'skipped' ? 'skipped' : s.key === firstTodo.value ? 'current' : 'waiting',
      stateLabel: kind === 'todo' ? __('To do') : undefined,
      testid: 'setup-step-' + s.key,
      dataState: kind,
    }
  }),
)
const byKey = computed(() => Object.fromEntries(steps.value.map((s) => [s.key, s])) as Record<StepKey, SetupStep>)

const num = (v: unknown) => (typeof v === 'number' ? v : Number(v) || 0)

/** The step's one or two lines (section 3.2). */
function lines(s: SetupStep): string[] {
  const kind = kindOf(s)
  switch (s.key) {
    case 'email':
      if (kind === 'done') return [__('Booking emails go out from {0}.', [String(s.detail.account || '')])]
      return s.can_do
        ? [__('Add the outgoing email account in Settings, Email. Until then no confirmations, reminders or invitations are sent.')]
        : [__('Until a System Manager adds an outgoing email account, no confirmations, reminders or invitations are sent. Emails that wait go out once it works.')]
    case 'integrations': {
      if (kind === 'done') return [__('Google keys are saved. Hosts can connect their calendars.')]
      return s.can_do
        ? [__('Add the Google keys so hosts can connect their calendars. Until then hosts see Not configured on Google. Jitsi video links work without keys.')]
        : [__('A System Manager adds the Google keys. Until then hosts see Not configured on Google. Jitsi video links work without keys.')]
    }
    case 'branding':
      return kind === 'done'
        ? [__('Booking pages and emails show {0}.', [orgName()])]
        : [__('Set your name, logo and colour. Until then booking pages and emails show the default name, Benchpress Scheduler.')]
    case 'people': {
      if (kind !== 'done') return [__('Invite the people who take bookings. Each gets an email to set a password. Until then nobody can be booked.')]
      const out = [plural(num(s.detail.hosts), '{0} host', '{0} hosts')]
      const invited = num(s.detail.invited)
      if (invited > 0) out.push(__('{0} invited, not signed in yet', [invited]))
      return out
    }
    case 'teams':
      return kind === 'done'
        ? [plural(num(s.detail.teams), '{0} team', '{0} teams')]
        : [__('Make a team for round robin and collective event types. Without one, hosts can make one-on-one and group event types.')]
  }
  return []
}

/** "Who: ..." from `by` and `can_do`. A role, never a person. */
function who(s: SetupStep): string {
  if (s.by === 'system_manager') return s.can_do ? __('System Manager (you)') : __('System Manager (Benchpress support on a hosted site)')
  return s.can_do ? __('Scheduler Admin (you)') : __('Scheduler Admin')
}

/** Email and integrations, done by a System Manager, when the signed-in admin is not one: Copy request. */
const wantsRequest = (s: SetupStep) => !s.done && !s.can_do && !!REQUESTS[s.key]

const ROUTES: Partial<Record<StepKey, { to: string; label: () => string }>> = {
  integrations: { to: '/integrations', label: () => __('Add keys') },
  branding: { to: '/branding', label: () => __('Open Branding') },
  people: { to: '/people', label: () => __('Open People') },
  teams: { to: '/teams', label: () => __('Create a team') },
}
/** Steps that show an action: every step that is not done (a done step has none). */
const actionSteps = computed(() => steps.value.filter((s) => !s.done))
const variantOf = (s: SetupStep) => (s.key === firstTodo.value ? 'primary' : 'secondary')

// Copy request: the result shows on the button for 4 s; a blocked clipboard shows the message to select by hand.
const copied = ref<StepKey | null>(null)
const failed = ref<StepKey | null>(null)
let copiedTimer: number | undefined

async function copyText(text: string): Promise<boolean> {
  try {
    if (!navigator.clipboard?.writeText) return false
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return false
  }
}
async function copyRequest(s: SetupStep) {
  const text = REQUESTS[s.key]?.() || ''
  if (await copyText(text)) {
    failed.value = null
    copied.value = s.key
    window.clearTimeout(copiedTimer)
    copiedTimer = window.setTimeout(() => (copied.value = null), 4000)
  } else {
    copied.value = null
    failed.value = s.key
  }
}
function selectAll(e: FocusEvent) {
  ;(e.target as HTMLTextAreaElement | null)?.select?.()
}

// Workspace is ready: "Hide" is remembered in this browser, per user.
const HIDE_KEY = 'sched.setup.ready.hidden.' + session.user
const hidden = ref(false)
try {
  hidden.value = localStorage.getItem(HIDE_KEY) === '1'
} catch {
  // storage blocked
}
function hide() {
  hidden.value = true
  try {
    localStorage.setItem(HIDE_KEY, '1')
  } catch {
    // storage blocked
  }
}
const showSteps = ref(false)
const hostsNext = ref(false)
const hostsNextUsed = ref(false)
function openHostsNext() {
  hostsNextUsed.value = true
  hostsNext.value = true
}
</script>

<template>
  <section
    v-if="!workspace.ready"
    class="rounded-surface border border-line bg-paper-2 p-4 sm:p-5"
    aria-labelledby="setup-title"
    data-testid="setup-checklist"
  >
    <div class="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
      <h2 id="setup-title" class="text-md font-semibold text-ink">{{ __('Set up the workspace') }}</h2>
      <p class="text-sm tabular-nums text-ink-2" data-testid="setup-progress">
        {{ __('{0} of {1} required steps done', [requiredDone, required.length]) }}
      </p>
    </div>
    <p class="mt-1 text-sm text-ink-2">{{ __('You do these steps first. Hosts can then do theirs.') }}</p>
    <UiStepper class="mt-3" :steps="stepperSteps" labelledby="setup-title" title-as="h3">
      <template #detail="{ step }">
        <div class="mt-1 max-w-[35rem] text-sm text-ink-2">
          <p v-for="(line, i) in lines(byKey[step.key as StepKey])" :key="i">{{ line }}</p>
          <p class="mt-1">{{ __('Who: {0}', [who(byKey[step.key as StepKey])]) }}</p>
        </div>
      </template>
      <template v-for="s in actionSteps" #[`action-${s.key}`]>
        <div v-if="wantsRequest(s)" class="flex w-full flex-col items-start gap-2">
          <UiButton
            :variant="variantOf(s)"
            icon="lucide-copy"
            class="max-sm:w-full"
            :label="copied === s.key ? __('Request copied') : __('Copy request')"
            :data-testid="'setup-copy-request-' + s.key"
            @click="copyRequest(s)"
          />
          <p aria-live="polite" class="text-sm text-ink-2" :data-testid="'setup-copy-result-' + s.key">
            <template v-if="copied === s.key">{{ __('Send it to your System Manager or to Benchpress support.') }}</template>
          </p>
          <div v-if="failed === s.key" class="w-full max-w-[35rem]">
            <p role="alert" class="mb-2 text-sm text-ink">{{ __('Could not copy. Select the text below and copy it yourself.') }}</p>
            <UiTextarea
              :model-value="REQUESTS[s.key]?.() || ''"
              :label="__('Request')"
              readonly
              :rows="4"
              :data-testid="'setup-request-text-' + s.key"
              @focus="selectAll"
            />
          </div>
        </div>
        <span v-else-if="s.key === 'email'" class="inline-flex max-sm:w-full" data-testid="setup-action-email">
          <UiButton
            :variant="variantOf(s)"
            :to="emailSettings"
            class="max-sm:w-full"
            :label="__('Set up email')"
            data-testid="email-banner-open"
          />
        </span>
        <UiButton
          v-else-if="ROUTES[s.key]"
          :variant="variantOf(s)"
          :to="ROUTES[s.key]?.to"
          class="max-sm:w-full"
          :label="ROUTES[s.key]?.label()"
          :data-testid="'setup-action-' + s.key"
        />
      </template>
    </UiStepper>
  </section>

  <!-- Once setup is done this is one quiet line (47-finish-review host 1): the state, then the three actions. The
       collapsible's root is display:contents, so its trigger sits in the line and the steps open on a row of their
       own below it (order-last, full width). Below 640 px the sentence is left out (the drawer says it) and the line
       is two rows: the state, then the three actions. -->
  <section
    v-else-if="!hidden"
    class="flex flex-wrap items-center gap-x-1 gap-y-1 rounded-surface border border-line bg-paper-2 px-4 py-1.5 text-sm sm:gap-x-4 sm:px-5 [&>.ui-collapsible]:contents [&_.ui-collapsible-content]:order-last [&_.ui-collapsible-content]:basis-full"
    aria-labelledby="setup-ready-title"
    data-testid="setup-ready"
  >
    <h2 id="setup-ready-title" class="flex items-center gap-2 font-semibold text-ink max-sm:basis-full">
      <span class="lucide-circle-check size-4 shrink-0 text-ok" aria-hidden="true"></span>{{ __('Workspace is ready') }}
    </h2>
    <p class="min-w-0 flex-[1_1_14rem] text-ink-2 max-sm:hidden">{{ __('Hosts can sign in and do their own steps.') }}</p>
    <UiButton variant="quiet" size="sm" class="max-sm:-ms-3" :label="__('What hosts do next')" data-testid="hosts-next-open" @click="openHostsNext" />
    <UiCollapsible
      v-model:open="showSteps"
      :label="showSteps ? __('Hide steps') : __('Show steps')"
      data-testid="setup-ready-toggle"
      content-testid="setup-ready-steps"
    >
      <UiStepper class="pb-2" :steps="stepperSteps" :label="__('Workspace steps')" title-as="h3">
        <template #detail="{ step }">
          <div class="mt-1 max-w-[35rem] text-sm text-ink-2">
            <p v-for="(line, i) in lines(byKey[step.key as StepKey])" :key="i">{{ line }}</p>
            <p class="mt-1">{{ __('Who: {0}', [who(byKey[step.key as StepKey])]) }}</p>
          </div>
        </template>
      </UiStepper>
    </UiCollapsible>
    <UiButton variant="quiet" size="sm" :label="__('Hide')" data-testid="setup-ready-hide" @click="hide" />
    <HostsNextDrawer v-if="hostsNextUsed" v-model:open="hostsNext" />
  </section>
</template>
