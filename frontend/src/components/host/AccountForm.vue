<script setup lang="ts">
// The signed-in person's own account (owner, 12 Dec 2026): photo, first and last name, email (read only) and time
// zone, read and saved on their own User through frappe.client (the app's User validate hook names each wrong field,
// user_account.check_own_account). Settings > Profile shows it to an
// admin with no host profile (the site's Administrator), who before saw only "You do not take bookings with this
// account". One UiForm; "Saved" beside Save until the next edit (no toast, ux spec 44 section 10); errors by their
// field. The header's name and avatar follow a save.
import { computed, onMounted, ref } from 'vue'
import { createResource } from 'frappe-ui'
import { __ } from '@/i18n'
import { UiAvatar, UiButton, UiCombobox, UiDataState, UiFileField, UiForm, UiInput, UiPanel, UiSkeleton, UiVisuallyHidden, stateOf } from '@/components/ui'
import { errorMessage } from '@/lib/errors'
import { browserZone, zoneOptions } from '@/lib/zones'
import { session } from '@/stores/session'

const USER = 'User'
const KEYS = ['first_name', 'last_name', 'user_image', 'time_zone'] as const
const userValues = createResource<Partial<Account> | null>({ url: 'frappe.client.get_value', method: 'GET' })
const setUser = createResource<Partial<Account>>({ url: 'frappe.client.set_value' })

/** The account as the form shows it; a user with no time zone of their own sees the browser's. */
function accountFrom(row: Partial<Account> | null): Account {
  return {
    email: row?.email || session.user,
    first_name: row?.first_name || '',
    last_name: row?.last_name || '',
    full_name: row?.full_name || session.user,
    user_image: row?.user_image || '',
    time_zone: row?.time_zone || browserZone(),
  }
}

interface Account {
  email: string
  first_name: string
  last_name: string
  full_name: string
  user_image: string
  time_zone: string
}

const data = ref<Account | null>(null)
const form = ref<Account | null>(null)
const loading = ref(true)
const loadError = ref<unknown>(null)
const saving = ref(false)
const errors = ref<Record<string, string>>({})
const serverError = ref<unknown>(null)
const status = ref<'idle' | 'saved'>('idle')
const uploading = ref(false)
const uploadError = ref('')

const state = computed(() => stateOf({ loading: loading.value, data: data.value, error: loadError.value }))
const dirty = computed(() => !!form.value && !!data.value && KEYS.some((k) => (form.value![k] || '') !== (data.value![k] || '')))
const displayName = computed(() => [form.value?.first_name, form.value?.last_name].filter(Boolean).join(' ') || form.value?.email || '')

async function load() {
  loading.value = true
  loadError.value = null
  try {
    const a = accountFrom(await userValues.fetch({ doctype: USER, filters: { name: session.user }, fieldname: ['email', 'full_name', ...KEYS] }))
    data.value = a
    form.value = { ...a }
  } catch (e) {
    loadError.value = e
  } finally {
    loading.value = false
  }
}
onMounted(load)

function edit<K extends keyof Account>(k: K, v: Account[K]) {
  if (!form.value) return
  form.value = { ...form.value, [k]: v }
  if (status.value === 'saved') status.value = 'idle'
}

async function onFile(f: File) {
  uploading.value = true
  uploadError.value = ''
  try {
    const fd = new FormData()
    fd.append('file', f, f.name)
    fd.append('is_private', '0')
    const headers: Record<string, string> = { Accept: 'application/json' }
    const csrf = (window as unknown as { csrf_token?: string }).csrf_token
    if (csrf) headers['X-Frappe-CSRF-Token'] = csrf
    const r = await fetch('/api/method/upload_file', { method: 'POST', body: fd, headers, credentials: 'same-origin' })
    if (!r.ok) throw new Error(String(r.status))
    const url = (await r.json())?.message?.file_url
    if (!url) throw new Error('no url')
    edit('user_image', url)
  } catch {
    uploadError.value = __('Could not upload the photo. Try again.')
  } finally {
    uploading.value = false
  }
}

async function save() {
  if (!form.value) return
  errors.value = {}
  serverError.value = null
  saving.value = true
  try {
    const values: Record<string, string> = { first_name: form.value.first_name, last_name: form.value.last_name, user_image: form.value.user_image }
    if (form.value.time_zone) values.time_zone = form.value.time_zone
    const a = accountFrom(await setUser.submit({ doctype: USER, name: session.user, fieldname: values }))
    data.value = a
    form.value = { ...a }
    status.value = 'saved'
    session.fullName = a.full_name || session.fullName
    session.image = a.user_image || ''
  } catch (e: unknown) {
    const fields = (e as { data?: { fields?: unknown } })?.data?.fields
    if (Array.isArray(fields) && fields.length) errors.value = Object.fromEntries(fields.map((f) => [String(f), errorMessage(e)]))
    else if (fields && typeof fields === 'object' && Object.keys(fields).length)
      errors.value = Object.fromEntries(Object.entries(fields as Record<string, unknown>).map(([k, m]) => [k, String(m)]))
    else serverError.value = e
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <UiDataState :state="state" :label="__('Your account')" data-testid="account-state" @retry="load">
    <template #loading>
      <UiVisuallyHidden>{{ __('Loading {0}', [__('Your account')]) }}</UiVisuallyHidden>
      <div class="max-w-[45rem]" aria-hidden="true"><UiSkeleton :rows="4" height="h-14" :delay="1000" :announce="false" /></div>
    </template>
    <UiForm v-if="form" :summary="false" :errors="errors" :server-error="serverError" class="grid max-w-[45rem] gap-6" data-testid="account-form" @submit="save">
      <UiPanel :title="__('Your account')">
        <div class="grid gap-5">
          <div class="flex flex-wrap items-center gap-4">
            <UiAvatar :src="form.user_image" :name="displayName" size="xl" decorative />
            <div class="flex flex-wrap items-center gap-2">
              <UiFileField
                :label="form.user_image ? __('Change photo') : __('Upload photo')"
                :file-label="__('Photo file')"
                :loading="uploading"
                :loading-text="__('Uploading')"
                :help="__('Choose a PNG, JPG or GIF image under 2 MB.')"
                :error="uploadError || errors.user_image"
                data-testid="account-photo-choose"
                input-testid="account-photo-file"
                @select="onFile"
                @reject="uploadError = ''"
              />
              <UiButton v-if="form.user_image" variant="quiet" size="sm" :label="__('Remove photo')" data-testid="account-photo-remove" @click="edit('user_image', '')" />
            </div>
          </div>
          <div class="grid gap-5 sm:grid-cols-2">
            <UiInput :model-value="form.first_name" name="first_name" :label="__('First name')" required maxlength="140" autocomplete="given-name" data-testid="account-first-name" @update:model-value="(v: string) => edit('first_name', v)" />
            <UiInput :model-value="form.last_name" name="last_name" :label="__('Last name')" maxlength="140" autocomplete="family-name" data-testid="account-last-name" @update:model-value="(v: string) => edit('last_name', v)" />
          </div>
          <div class="grid gap-1">
            <p class="text-sm font-medium text-ink">{{ __('Email') }}</p>
            <p class="text-sm text-ink-2 [overflow-wrap:anywhere]" data-testid="account-email">{{ form.email }}</p>
          </div>
          <UiCombobox
            :model-value="form.time_zone"
            :options="zoneOptions(form.time_zone)"
            :label="__('Time zone')"
            :help="__('Times in this app show in this zone.')"
            :clearable="false"
            :error="errors.time_zone"
            data-testid="account-timezone"
            @update:model-value="(v) => v && edit('time_zone', String(v))"
          />
        </div>
      </UiPanel>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
        <UiButton type="submit" variant="primary" :label="__('Save')" :loading="saving" data-testid="account-save" />
        <p role="status" aria-live="polite" class="text-sm">
          <span v-if="status === 'saved' && !dirty" class="inline-flex items-center gap-1.5 text-ink-2" data-testid="account-saved"
            ><span class="lucide-check size-4 shrink-0 text-ok" aria-hidden="true"></span>{{ __('Saved') }}</span
          >
          <span v-else-if="dirty" class="text-ink-2" data-testid="account-unsaved">{{ __('Unsaved changes') }}</span>
        </p>
      </div>
    </UiForm>
  </UiDataState>
</template>
