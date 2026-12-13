<script setup lang="ts">
// Details tab (44-ux-spec.md section 6.2): owner (new only), title (the only required field), link name (follows the
// title until the host edits it), duration (a list plus Custom minutes), kind, description, colour, confirmation,
// secret link, on/off, then reminders. Edits `form` in place; `errors` show under their field, tied with
// aria-describedby by the kit. A host in no team reads under Round robin and Collective who makes teams (section 3.6).
import { __, plural } from '@/i18n'
import { computed, ref, watch } from 'vue'
import { UiButton, UiInput, UiNumberField, UiRadioGroup, UiSelect, UiSwitch, UiTextarea } from '@/components/ui'
import { session } from '@/stores/session'
import ColorSwatches from './ColorSwatches.vue'
import { DURATION_PRESETS, KINDS, TEAM_KINDS, ownableTeams, slugify, type EventTypeForm, type FieldErrors, type Kind } from './model'

export interface TeamLite {
  name: string
  title: string
  slug: string
  /** From host.list_teams: the user may create and change this team's event types (a team manager or an admin). */
  can_manage?: boolean
}
const props = defineProps<{ form: EventTypeForm; errors: FieldErrors; teams: TeamLite[]; isNew: boolean }>()

const slugTouched = ref(!props.isNew)
watch(
  () => props.form.title,
  (t) => {
    if (props.isNew && !slugTouched.value) props.form.slug = slugify(t)
  },
)
function onSlug(v: string) {
  slugTouched.value = true
  // From now on the host's link address is sent; until then the server picks a free one from the title (30 G9).
  props.form.slug_auto = false
  props.form.slug = v.toLowerCase().replace(/[^a-z0-9-]/g, '-').slice(0, 50)
}

const team = computed(() => props.teams.find((t) => t.name === props.form.team))
const prefix = computed(() => {
  if (props.form.route_key) return '/book/' + props.form.route_key.replace(/[^/]*$/, '')
  return props.form.owner_kind === 'Team' ? `/book/t/${team.value?.slug || '…'}/` : `/book/h/${session.host?.slug || '…'}/`
})

const ownTeams = computed(() => ownableTeams(props.teams))
const ownerOptions = computed(() => [
  { value: 'me', label: __('Me') },
  ...ownTeams.value.map((t) => ({ value: 'team:' + t.name, label: __('Team: {0}', [t.title]) })),
])
const owner = computed(() => (props.form.owner_kind === 'Team' ? 'team:' + props.form.team : 'me'))
function setOwner(v: string | number | null) {
  const s = String(v)
  if (s === 'me') {
    props.form.owner_kind = 'Host'
    props.form.team = ''
    if (TEAM_KINDS.includes(props.form.kind)) props.form.kind = 'One-on-one'
  } else {
    props.form.owner_kind = 'Team'
    props.form.team = s.slice(5)
    if (!TEAM_KINDS.includes(props.form.kind)) props.form.kind = 'Round robin'
  }
}

const kindHelp: Record<Kind, string> = {
  'One-on-one': __('One host, one invitee'),
  'Round robin': __('Rotates between team members'),
  Collective: __('All team members attend'),
  Group: __('Several invitees share one time'),
}
// A new event type owned by Me: picking Round robin or Collective makes the first team the user can own the owner,
// instead of leaving those kinds switched off until the owner is changed by hand.
const switchTeam = computed(() => (props.isNew && props.form.owner_kind !== 'Team' ? ownTeams.value[0] : undefined))
watch(
  () => props.form.kind,
  (k) => {
    if (switchTeam.value && TEAM_KINDS.includes(k)) setOwner('team:' + switchTeam.value.name)
  },
)
const kindLabels: Record<Kind, string> = { 'One-on-one': __('One-on-one'), 'Round robin': __('Round robin'), Collective: __('Collective'), Group: __('Group') }
const kindOptions = computed(() =>
  KINDS.map((k) => {
    const teamOwned = props.form.owner_kind === 'Team'
    const switches = TEAM_KINDS.includes(k) && !!switchTeam.value
    const blocked = (TEAM_KINDS.includes(k) && !teamOwned && !switches) || (!TEAM_KINDS.includes(k) && teamOwned)
    const noTeam = !props.teams.length
    return {
      value: k,
      label: kindLabels[k],
      help: blocked
        ? teamOwned
          ? __('For one host only')
          : noTeam
            ? __('Needs a team. A Scheduler admin in your workspace makes teams.')
            : __('Needs a team')
        : switches
          ? __('Uses Team: {0}', [switchTeam.value!.title])
          : kindHelp[k],
      disabled: blocked,
      disabledReason: blocked && teamOwned
        ? __('Team links use Round robin or Collective. Choose Me as the owner for this.')
        : blocked
          ? ownTeams.value.length
            ? __('Choose a team as the owner to use this.')
            : props.teams.length
              ? __('Only a team manager or an admin can make team event types.')
              : __('You are not in a team yet.')
          : undefined,
    }
  }),
)

// Duration: presets plus "Custom" with a number field.
const customDuration = ref(!DURATION_PRESETS.includes(props.form.duration_minutes))
watch(
  () => props.form.duration_minutes,
  (m) => {
    if (!customDuration.value && !DURATION_PRESETS.includes(m)) customDuration.value = true
  },
)
const durationOptions = computed(() => [...DURATION_PRESETS.map((m) => ({ value: m, label: __('{0} min', [m]) })), { value: 'custom', label: __('Custom') }])
const durationValue = computed(() => (customDuration.value ? 'custom' : props.form.duration_minutes))
function setDuration(v: string | number | null) {
  if (v === 'custom') {
    customDuration.value = true
  } else {
    customDuration.value = false
    props.form.duration_minutes = Number(v)
  }
}
const customMinutes = computed(() => (Number.isFinite(props.form.duration_minutes) ? props.form.duration_minutes : null))
function setCustomDuration(v: number | null) {
  props.form.duration_minutes = v == null ? NaN : v
}

// Reminders
const BEFORE = [
  { value: 1440, label: __('1 day before') },
  { value: 120, label: __('2 hours before') },
  { value: 60, label: __('1 hour before') },
  { value: 30, label: __('30 minutes before') },
]
const beforeOptions = (current: number) => (BEFORE.some((b) => b.value === current) ? BEFORE : [...BEFORE, { value: current, label: plural(current, '{0} minute before', '{0} minutes before') }])
const WHO = [
  { value: 'Invitee', label: __('Invitee') },
  { value: 'Host', label: __('Host') },
  { value: 'Both', label: __('Invitee and host') },
]
// The server allows at most 5 reminders (MAX_REMINDERS in scheduler_event_type.py): the button stops there.
const MAX_REMINDERS = 5
const reminderFull = computed(() => props.form.reminders.length >= MAX_REMINDERS)
function addReminder() {
  if (reminderFull.value) return
  const used = props.form.reminders.map((r) => r.minutes_before)
  const next = BEFORE.find((b) => !used.includes(b.value))?.value ?? 60
  props.form.reminders.push({ minutes_before: next, recipient: 'Invitee' })
}
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="tab-details">
    <UiSelect
      v-if="isNew"
      :model-value="owner"
      :options="ownerOptions"
      :label="__('Who is this for?')"
      :help="ownTeams.length ? __('Pick a team to use round robin or collective.') : undefined"
      :error="errors.team"
      data-testid="f-owner"
      @update:model-value="setOwner"
    />
    <UiInput v-model="form.title" :label="__('Title')" name="title" maxlength="140" :error="errors.title" data-testid="f-title" autocomplete="off" />
    <div class="flex flex-col gap-1">
      <UiInput
        :model-value="form.slug"
        :label="__('Link name')"
        name="slug"
        :error="errors.slug"
        :help="__('Letters, numbers and dashes. It follows the title until you change it.')"
        maxlength="50"
        data-testid="f-slug"
        autocomplete="off"
        spellcheck="false"
        @update:model-value="onSlug"
      />
      <p class="break-all text-sm text-ink-2" data-testid="slug-prefix">{{ prefix }}{{ form.slug }}</p>
    </div>

    <div class="grid gap-4 sm:grid-cols-2">
      <UiSelect :model-value="durationValue" :options="durationOptions" :label="__('Duration')" :error="customDuration ? undefined : errors.duration_minutes" data-testid="f-duration" @update:model-value="setDuration" />
      <UiNumberField
        v-if="customDuration"
        :model-value="customMinutes"
        :min="5"
        :max="720"
        :buttons="false"
        :suffix="__('min')"
        :label="__('Minutes')"
        name="duration_minutes"
        :error="errors.duration_minutes"
        data-testid="f-duration-custom"
        @update:model-value="setCustomDuration"
      />
    </div>

    <UiRadioGroup v-model="form.kind" :options="kindOptions" variant="cards" orientation="horizontal" :label="__('Kind')" :error="errors.kind" data-testid="f-kind" />

    <UiTextarea v-model="form.description" :label="__('Description')" name="description" optional :rows="3" maxlength="4000" :error="errors.description" data-testid="f-description" />

    <ColorSwatches v-model="form.color" :error="errors.color" />

    <div class="flex flex-col gap-3">
      <UiSwitch v-model="form.requires_confirmation" :label="__('Needs my confirmation')" :help="__('You accept or decline each request before it is booked.')" data-testid="f-confirm" />
      <UiSwitch v-model="form.is_secret" :label="__('Hide from my booking page')" :help="__('Only people who have the link can book. It is not listed.')" data-testid="f-secret" />
      <UiSwitch v-model="form.is_active" :label="__('Active')" :help="__('When off, the link shows Page not found.')" data-testid="f-active" />
    </div>

    <section aria-labelledby="et-reminders" class="flex flex-col gap-3 border-t border-line pt-6" data-testid="reminders">
      <h3 id="et-reminders" class="text-md font-semibold text-ink">{{ __('Reminders') }}</h3>
      <p v-if="!form.reminders.length" class="text-sm text-ink-2">{{ __('No reminders. Confirmation emails are always sent.') }}</p>
      <div v-for="(r, i) in form.reminders" :key="i" class="grid items-end gap-2 sm:grid-cols-[1fr_1fr_auto]" :data-testid="'reminder-' + i">
        <UiSelect v-model="r.minutes_before" :options="beforeOptions(r.minutes_before)" :label="__('When')" />
        <UiSelect v-model="r.recipient" :options="WHO" :label="__('Send to')" />
        <UiButton variant="quiet" icon="lucide-x" :aria-label="__('Remove reminder')" @click="form.reminders.splice(i, 1)" />
      </div>
      <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
        <UiButton
          variant="secondary"
          size="sm"
          icon="lucide-plus"
          :label="__('Add reminder')"
          :disabled="reminderFull"
          :aria-describedby="reminderFull ? 'et-reminders-max' : undefined"
          data-testid="add-reminder"
          @click="addReminder"
        />
        <p v-if="reminderFull" id="et-reminders-max" class="text-sm text-ink-2" data-testid="reminders-max">{{ __('Up to 5 reminders.') }}</p>
      </div>
    </section>
  </div>
</template>
