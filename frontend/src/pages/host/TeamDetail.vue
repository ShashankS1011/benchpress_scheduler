<script setup lang="ts">
// Team detail (ux spec 44 section 6.7, plan S-09, T-34): the team's members and its round robin counts (TeamCounts).
// "Edit team" shows for a manager or an admin (server: can_manage); it opens a UiDialog with UiForm: the name and the
// description, and for an admin the members with their Manager switch and "Add a member" (UiCombobox). A manager who
// is not an admin edits only the name and the description (SEC-03: the server refuses member changes from a
// manager) and reads the note `team-members-note`. Only an admin sees "Remove" on a member's row, which asks through
// UiAlertDialog first (section 9 row 7). The six states go through UiDataState; a 403 or 404 on the team is
// "You are not in this team" (`team-forbidden`). No success toast: the page shows the saved values (section 10).
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { createResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import TeamCounts from '@/components/host/TeamCounts.vue'
import {
  UiAlertDialog,
  UiBadge,
  UiButton,
  UiCombobox,
  UiDataState,
  UiDialog,
  UiForm,
  UiInput,
  UiPanel,
  UiSkeleton,
  UiSwitch,
  UiTable,
  UiTextarea,
  UiVisuallyHidden,
  failureState,
  type UiDataStatus,
} from '@/components/ui'
import { __ } from '@/i18n'
import { errorMessage } from '@/lib/errors'
import { getMyHost } from '@/lib/myHost'
import { isAdmin } from '@/stores/session'

interface Member { host: string; display_name: string; is_manager: number }
interface Team { name: string; title: string; slug: string; description?: string; can_manage?: boolean; members: Member[] }
/** A Scheduler Team as frappe.client answers it. */
interface TeamDoc { name: string; title: string; slug: string; description?: string | null; members?: { host: string; is_manager: number }[] }

const TEAM = 'Scheduler Team'
const getTeam = createResource<TeamDoc>({ url: 'frappe.client.get', method: 'GET' })
const setValue = createResource<TeamDoc>({ url: 'frappe.client.set_value' })
const hostNames = createResource<{ name: string; display_name: string }[]>({ url: 'frappe.client.get_list', method: 'GET' })
const activeHosts = createResource<{ name: string; display_name: string }[]>({ url: 'frappe.client.get_list', method: 'GET' })
/** Display names of the hosts seen so far (members, and hosts added in the editor). */
const names = new Map<string, string>()

async function readNames(hosts: string[]) {
  const missing = hosts.filter((host) => !names.has(host))
  if (!missing.length) return
  const rows = await hostNames.fetch({ doctype: 'Scheduler Host', fields: ['name', 'display_name'], filters: { name: ['in', missing] }, limit_page_length: missing.length })
  for (const row of rows || []) names.set(row.name, row.display_name)
}
/** The screen's team: members with their names, and whether the signed-in person may edit it (a manager or an admin). */
async function teamFrom(doc: TeamDoc | null): Promise<Team> {
  if (!doc) throw Object.assign(new Error(__('Not found.')), { status: 404 })
  const rows = doc.members || []
  await readNames(rows.map((m) => m.host))
  const me = await getMyHost().catch(() => null)
  return {
    name: doc.name,
    title: doc.title,
    slug: doc.slug,
    description: doc.description || '',
    can_manage: isAdmin() || rows.some((m) => !!me && m.host === me && !!m.is_manager),
    members: rows.map((m) => ({ host: m.host, display_name: names.get(m.host) || '', is_manager: m.is_manager ? 1 : 0 })),
  }
}

const route = useRoute()
const name = computed(() => String(route.params.name || ''))
const team = ref<Team | null>(null)
const loading = ref(true)
const error = ref<any>(null)
const admin = isAdmin()
const canEdit = computed(() => !!team.value && (admin || !!team.value.can_manage))
const canEditMembers = admin
const counts = ref<InstanceType<typeof TeamCounts> | null>(null)

const state = computed<UiDataStatus>(() => {
  if (team.value) return team.value.members.length ? 'ready' : 'empty'
  if (error.value) return error.value?.status === 404 ? 'forbidden' : failureState(error.value)
  return 'loading'
})

async function load() {
  loading.value = true
  error.value = null
  try {
    team.value = await teamFrom(await getTeam.fetch({ doctype: TEAM, name: name.value }))
  } catch (e) {
    error.value = e
    team.value = null
  } finally {
    loading.value = false
  }
}

// -- Edit team --------------------------------------------------------------------------------------------------
const editing = ref(false)
const saving = ref(false)
const saveError = ref<unknown>(null)
const saveFailed = ref('')
const form = ref<{ title: string; description: string; members: Member[] }>({ title: '', description: '', members: [] })
const added = ref<Set<string>>(new Set())
const picker = ref<{ label: string; value: string }[]>([])
const addHost = ref<string | number | null>(null)

async function openEdit() {
  if (!team.value) return
  form.value = {
    title: team.value.title,
    description: team.value.description || '',
    members: team.value.members.map((m) => ({ ...m })),
  }
  saveError.value = null
  saveFailed.value = ''
  addHost.value = null
  added.value = new Set()
  editing.value = true
  if (!canEditMembers) return
  try {
    const hosts = await activeHosts.fetch({ doctype: 'Scheduler Host', fields: ['name', 'display_name'], filters: { is_active: 1 }, order_by: 'display_name asc', limit_page_length: 500 })
    for (const h of hosts || []) names.set(h.name, h.display_name)
    picker.value = (hosts || []).map((h) => ({ label: h.display_name || h.name, value: h.name }))
  } catch {
    picker.value = []
  }
}

const addable = computed(() => picker.value.filter((h) => !form.value.members.some((m) => m.host === h.value)))
watch(addHost, (v) => {
  if (!v) return
  const h = picker.value.find((p) => p.value === v)
  form.value.members.push({ host: String(v), display_name: h?.label || String(v), is_manager: 0 })
  added.value = new Set([...added.value, String(v)])
  addHost.value = null
})
function dropAdded(host: string) {
  form.value.members = form.value.members.filter((m) => m.host !== host)
  const next = new Set(added.value)
  next.delete(host)
  added.value = next
}

async function save() {
  saving.value = true
  saveError.value = null
  saveFailed.value = ''
  try {
    const values = {
      title: form.value.title.trim(),
      description: form.value.description,
      ...(canEditMembers ? { members: form.value.members.map((m) => ({ host: m.host, is_manager: m.is_manager ? 1 : 0 })) } : {}),
    }
    team.value = await teamFrom(await setValue.submit({ doctype: TEAM, name: name.value, fieldname: values }))
    editing.value = false
    counts.value?.reload()
  } catch (e: any) {
    const fields = e?.data?.fields
    if (fields && typeof fields === 'object' && Object.keys(fields).length && !('members' in fields)) saveError.value = e
    else saveFailed.value = __('Not saved. {0}', [errorMessage(e)])
  } finally {
    saving.value = false
  }
}

// -- Remove a member (admin only; asks first) ---------------------------------------------------------------------
const removing = ref<Member | null>(null)
const removeBusy = ref(false)
const removeError = ref('')
function askRemove(m: Member) {
  removeError.value = ''
  removing.value = m
}
async function removeMember() {
  if (!team.value || !removing.value) return
  const gone = removing.value.host
  removeBusy.value = true
  removeError.value = ''
  try {
    const members = team.value.members.filter((m) => m.host !== gone).map((m) => ({ host: m.host, is_manager: m.is_manager ? 1 : 0 }))
    team.value = await teamFrom(await setValue.submit({ doctype: TEAM, name: name.value, fieldname: { members } }))
    removing.value = null
    counts.value?.reload()
  } catch (e) {
    removeError.value = errorMessage(e)
  } finally {
    removeBusy.value = false
  }
}

const memberColumns = computed(() => [
  { key: 'name', label: __('Name'), primary: true },
  { key: 'role', label: __('Role') },
  ...(admin ? [{ key: 'actions', label: __('Actions'), align: 'right' as const }] : []),
])

onMounted(load)
watch(name, load)
</script>

<template>
  <PageHeader :title="team?.title || __('Team')" :subtitle="team?.description || undefined" :back="{ label: __('Teams'), to: '/teams', testid: 'back-teams' }">
    <template v-if="canEdit" #actions>
      <UiButton icon="lucide-pencil" :label="__('Edit team')" data-testid="team-edit" @click="openEdit" />
    </template>
  </PageHeader>

  <UiDataState :state="state" :label="__('This team')" data-testid="team-state" @retry="load">
    <template #loading>
      <UiVisuallyHidden>{{ __('Loading {0}', [__('Team')]) }}</UiVisuallyHidden>
      <div class="grid items-start gap-6 xl:grid-cols-2" aria-hidden="true">
        <UiSkeleton :rows="4" height="h-11" :delay="1000" :announce="false" />
        <UiSkeleton :rows="4" height="h-11" :delay="1000" :announce="false" />
      </div>
    </template>

    <template #error>
      <div role="alert" class="max-w-[30rem] py-2" data-testid="team-error">
        <h2 class="text-md font-semibold text-ink">{{ __('This team did not load') }}</h2>
        <!-- M10 (CEO-R, T-51): this state is a server failure; a lost connection is the offline state. -->
        <p class="mt-1 text-sm text-ink-2">{{ __('The server ran into a problem. Trying again may help.') }}</p>
        <UiButton class="mt-4" :label="__('Try again')" data-testid="team-retry" @click="load" />
      </div>
    </template>

    <template #forbidden>
      <div class="max-w-[30rem] py-2" data-testid="team-forbidden">
        <h2 class="text-md font-semibold text-ink">{{ __('You are not in this team') }}</h2>
        <p class="mt-1 text-sm text-ink-2">{{ __('Only its members and Scheduler admins can open it. Ask a Scheduler admin in your workspace to add you.') }}</p>
        <UiButton class="mt-4" to="/teams" :label="__('Teams')" data-testid="team-forbidden-teams" />
      </div>
    </template>

    <template #empty>
      <div v-if="team" class="grid items-start gap-6 xl:grid-cols-2">
        <UiPanel :title="__('Members')" data-testid="team-members">
          <div class="max-w-[30rem]" data-testid="team-members-empty">
            <h3 class="text-md font-semibold text-ink">{{ __('No members yet') }}</h3>
            <p class="mt-1 text-sm text-ink-2">{{ __('Add the hosts who share this team\'s bookings.') }}</p>
            <UiButton v-if="admin" class="mt-4" icon="lucide-user-plus" :label="__('Add a member')" data-testid="team-members-add" @click="openEdit" />
          </div>
        </UiPanel>
        <TeamCounts ref="counts" :team="team.name" />
      </div>
    </template>

    <div v-if="team" class="grid items-start gap-6 xl:grid-cols-2">
      <UiPanel :title="__('Members')" data-testid="team-members">
        <UiTable
          :columns="memberColumns"
          :rows="team.members"
          row-key="host"
          :hover="false"
          :caption="__('Members of {0}', [team.title])"
          :row-testid="(m: Member) => 'member-' + m.host"
        >
          <template #cell-name="{ row }">
            <span class="font-medium text-ink">{{ row.display_name || row.host }}</span>
          </template>
          <template #cell-role="{ row }">
            <UiBadge v-if="row.is_manager" tone="soft-primary">{{ __('Manager') }}</UiBadge>
            <span v-else class="text-ink-2">{{ __('Member') }}</span>
          </template>
          <template #cell-actions="{ row }">
            <UiButton
              variant="secondary"
              size="sm"
              :label="__('Remove')"
              :aria-label="__('Remove {0} from {1}', [row.display_name || row.host, team.title])"
              :data-testid="'member-remove-' + row.host"
              @click="askRemove(row)"
            />
          </template>
        </UiTable>
        <p v-if="team.can_manage && !admin" class="mt-4 text-sm text-ink-2" data-testid="team-members-note">{{ __('Only a Scheduler admin can add or remove members or change who is a manager.') }}</p>
      </UiPanel>
      <TeamCounts ref="counts" :team="team.name" />
    </div>
  </UiDataState>

  <UiDialog :open="editing" :title="__('Edit team')" size="md" :show-close="false" data-testid="team-edit-dialog" @update:open="(v) => (editing = v)">
    <UiForm :summary="false" :server-error="saveError" class="grid gap-4" data-testid="team-edit-form" @submit="save">
      <UiInput
        v-model="form.title"
        name="title"
        maxlength="140"
        required
        :required-message="__('Give the team a name.')"
        :label="__('Team name')"
        autocomplete="off"
        data-testid="team-title"
      />
      <UiTextarea v-model="form.description" name="description" optional :rows="2" maxlength="2000" :label="__('Description')" data-testid="team-description" />

      <div v-if="!canEditMembers" data-testid="team-members-readonly">
        <p class="text-sm font-medium text-ink">{{ __('Members') }}</p>
        <ul class="mt-1 divide-y divide-line">
          <li v-for="m in form.members" :key="m.host" class="flex min-h-10 items-center justify-between gap-3 py-1.5">
            <span class="text-sm text-ink">{{ m.display_name || m.host }}</span>
            <UiBadge v-if="m.is_manager" tone="soft-primary">{{ __('Manager') }}</UiBadge>
            <span v-else class="text-sm text-ink-2">{{ __('Member') }}</span>
          </li>
        </ul>
      </div>
      <div v-else>
        <p class="text-sm font-medium text-ink">{{ __('Members') }}</p>
        <ul class="mt-1 divide-y divide-line" data-testid="team-edit-members">
          <li v-for="m in form.members" :key="m.host" class="flex min-h-11 flex-wrap items-center justify-between gap-x-3 py-1">
            <span class="min-w-0 truncate text-sm text-ink">{{ m.display_name || m.host }}</span>
            <span class="flex items-center gap-1">
              <UiSwitch
                :model-value="!!m.is_manager"
                :label="__('Manager')"
                :aria-label="__('{0} is a manager', [m.display_name || m.host])"
                @update:model-value="(v: boolean) => (m.is_manager = v ? 1 : 0)"
              />
              <UiButton v-if="added.has(m.host)" variant="quiet" icon="lucide-x" :aria-label="__('Take {0} off the list', [m.display_name || m.host])" @click="dropAdded(m.host)" />
            </span>
          </li>
        </ul>
        <UiCombobox
          v-if="addable.length"
          v-model="addHost"
          :options="addable"
          :label="__('Add a member')"
          :placeholder="__('Type a name')"
          class="mt-3"
          data-testid="team-add-member"
        />
      </div>
      <p v-if="saveFailed" role="alert" class="text-sm font-medium text-danger" data-testid="team-save-error">{{ saveFailed }}</p>
      <div class="mt-2 flex flex-wrap items-center justify-end gap-2">
        <UiButton :label="__('Cancel')" data-testid="team-cancel" @click="editing = false" />
        <UiButton variant="primary" type="submit" :loading="saving" :label="__('Save')" data-testid="team-save" />
      </div>
    </UiForm>
  </UiDialog>

  <UiAlertDialog
    :open="!!removing"
    :title="__('Remove {0} from {1}?', [removing?.display_name || removing?.host || '', team?.title || ''])"
    :description="__('They stop getting this team\'s round robin and collective bookings. Their bookings so far stay.')"
    :cancel-label="__('Keep member')"
    :confirm-label="__('Remove member')"
    :loading="removeBusy"
    cancel-testid="member-remove-keep"
    confirm-testid="member-remove-confirm"
    data-testid="member-remove-dialog"
    @update:open="(v: boolean) => !v && (removing = null)"
    @confirm="removeMember"
  >
    <p v-if="removeError" role="alert" class="text-sm font-medium text-danger" data-testid="member-remove-error">{{ removeError }}</p>
  </UiAlertDialog>
</template>
