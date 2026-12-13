<script setup lang="ts">
// Teams (ux spec 44 section 6.6, plan S-08, T-34): the teams the user may read, as one list in one panel (not a card
// grid). Each row: the team name (a link to the team), its slug, "{0} members", and the badges "Manager" (the viewer
// manages it) and "Off". An admin gets "New team" (a UiDialog with UiForm; frappe.client.insert of a Scheduler Team,
// the slug made from the name), which then opens the new team; a host never sees it. The six states go
// through UiDataState: a host in no team sees "You are not in a team yet" (the server answers an empty list), an
// admin with no team sees "No teams yet" with "New team"; a 403 is the standard permission-denied state.
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { createResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import WatchVideo from '@/components/common/WatchVideo.vue'
import { UiBadge, UiButton, UiDataState, UiDialog, UiForm, UiInput, UiLink, UiPanel, UiSkeleton, UiTextarea, UiVisuallyHidden, stateOf } from '@/components/ui'
import { api } from '@/api'
import { __, plural } from '@/i18n'
import { errorMessage } from '@/lib/errors'
import { isAdmin } from '@/stores/session'

interface TeamRow { name: string; title: string; slug: string; member_count: number; is_active?: number; can_manage?: boolean }
const insertTeam = createResource<{ name: string }>({ url: 'frappe.client.insert' })
const router = useRouter()
const admin = isAdmin()
const rows = ref<TeamRow[] | null>(null)
const loading = ref(true)
const error = ref<unknown>(null)
const state = computed(() => stateOf({ loading: loading.value, data: rows.value, error: error.value }))

async function load() {
  loading.value = true
  error.value = null
  try {
    const r = await api.get<TeamRow[]>('host.list_teams', {})
    rows.value = Array.isArray(r) ? r : []
  } catch (e) {
    error.value = e
  } finally {
    loading.value = false
  }
}
onMounted(load)

// -- New team (admin only) ------------------------------------------------------------------------------------
const creating = ref(false)
const saving = ref(false)
const createError = ref<unknown>(null)
const createFailed = ref('')
const draft = ref({ title: '', description: '' })

function openCreate() {
  draft.value = { title: '', description: '' }
  createError.value = null
  createFailed.value = ''
  creating.value = true
}
// The server needs a slug (3 to 50 characters: a-z, 0-9, hyphens); it is made from the name and kept unique among the
// teams an admin sees (an admin sees every team).
const RESERVED = new Set(['team', 'r', 'e', 'embed', 'api', 'assets'])
function slugFor(title: string): string {
  let base = title
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 44)
    .replace(/-+$/g, '')
  if (base.length < 3 || RESERVED.has(base)) base = ('team-' + base).replace(/-+$/g, '')
  if (base.length < 3) base = 'team'
  const taken = new Set((rows.value || []).map((r) => r.slug))
  let slug = base
  for (let n = 2; taken.has(slug) || RESERVED.has(slug); n++) slug = `${base}-${n}`
  return slug
}
async function create() {
  saving.value = true
  createError.value = null
  createFailed.value = ''
  try {
    const t = await insertTeam.submit({
      doc: { doctype: 'Scheduler Team', title: draft.value.title.trim(), slug: slugFor(draft.value.title.trim()), description: draft.value.description.trim() },
    })
    creating.value = false
    await router.push('/teams/' + encodeURIComponent(t?.name || ''))
  } catch (e: any) {
    const fields = e?.data?.fields
    if (fields && typeof fields === 'object' && Object.keys(fields).length) createError.value = e
    else createFailed.value = __('Not saved. {0}', [errorMessage(e)])
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <PageHeader :title="__('Teams')" :subtitle="__('Team members and how bookings are shared')">
    <template #actions>
      <WatchVideo :videos="['teams', 'create-team', 'round-robin']" />
      <UiButton v-if="admin" variant="primary" icon="lucide-plus" :label="__('New team')" data-testid="team-new" @click="openCreate" />
    </template>
  </PageHeader>

  <UiDataState
    :state="state"
    :label="__('Teams')"
    :forbidden-text="__('Your role cannot see teams. Ask a Scheduler admin in your workspace for access.')"
    data-testid="teams-state"
    @retry="load"
  >
    <template #loading>
      <UiVisuallyHidden>{{ __('Loading {0}', [__('Teams')]) }}</UiVisuallyHidden>
      <UiSkeleton :rows="3" height="h-16" :delay="1000" :announce="false" />
    </template>

    <template #empty>
      <div class="max-w-[30rem] py-2" data-testid="teams-empty">
        <template v-if="admin">
          <h2 class="text-md font-semibold text-ink">{{ __('No teams yet') }}</h2>
          <p class="mt-1 text-sm text-ink-2">{{ __('Make a team for round robin and collective event types.') }}</p>
          <UiButton class="mt-4" icon="lucide-plus" :label="__('New team')" data-testid="teams-empty-new" @click="openCreate" />
        </template>
        <template v-else>
          <h2 class="text-md font-semibold text-ink">{{ __('You are not in a team yet') }}</h2>
          <p class="mt-1 text-sm text-ink-2">{{ __('A Scheduler admin in your workspace adds people to teams. Round robin and collective event types need a team.') }}</p>
        </template>
      </div>
    </template>

    <UiPanel flush :aria-label="__('Teams')">
      <ul class="divide-y divide-line" data-testid="teams-list">
        <li v-for="t in rows || []" :key="t.name" class="flex min-h-16 flex-wrap items-center gap-x-4 gap-y-1 px-5 py-3">
          <div class="flex min-w-0 flex-1 basis-60 items-baseline gap-x-3 gap-y-0.5 max-sm:flex-wrap">
            <UiLink :to="'/teams/' + encodeURIComponent(t.name)" tone="ink" standalone class="font-semibold" :data-testid="'team-' + t.name">{{ t.title }}</UiLink>
            <span class="truncate text-sm text-ink-2">{{ t.slug }}</span>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-sm tabular-nums text-ink-2">{{ plural(t.member_count, '{0} member', '{0} members') }}</span>
            <UiBadge v-if="t.can_manage && !admin" tone="soft-primary">{{ __('Manager') }}</UiBadge>
            <UiBadge v-if="t.is_active === 0">{{ __('Off') }}</UiBadge>
          </div>
        </li>
      </ul>
    </UiPanel>
  </UiDataState>

  <UiDialog v-if="admin" v-model:open="creating" :title="__('New team')" size="md" :show-close="false" data-testid="team-new-dialog">
    <UiForm :summary="false" :server-error="createError" class="grid gap-4" data-testid="team-new-form" @submit="create">
      <UiInput
        v-model="draft.title"
        name="title"
        maxlength="140"
        required
        :required-message="__('Give the team a name.')"
        :label="__('Team name')"
        autocomplete="off"
        data-testid="team-new-title"
      />
      <UiTextarea v-model="draft.description" name="description" optional :rows="3" maxlength="2000" :label="__('Description')" data-testid="team-new-description" />
      <p class="text-sm text-ink-2">{{ __('You add members on the team\'s page next.') }}</p>
      <p v-if="createFailed" role="alert" class="text-sm font-medium text-danger" data-testid="team-new-error">{{ createFailed }}</p>
      <div class="mt-2 flex flex-wrap items-center justify-end gap-2">
        <UiButton :label="__('Cancel')" data-testid="team-new-cancel" @click="creating = false" />
        <UiButton variant="primary" type="submit" :loading="saving" :label="__('Create team')" data-testid="team-new-save" />
      </div>
    </UiForm>
  </UiDialog>
</template>
