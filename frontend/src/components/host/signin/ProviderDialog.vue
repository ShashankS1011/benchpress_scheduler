<script setup lang="ts">
// A named provider's keys in a short dialog (design.md §5.3), like the Google and Zoho keys on Calendars and apps:
// about 500 px, never scrolling at 768. Add: Frappe's fixed addresses come from SocialLoginKey.get_social_login_provider
// on an unsaved record, the admin adds the keys (Keycloak also its realm and an optional button label), and the record
// is inserted on. Edit: only what changed is sent; a secret is sent only when typed (an empty one would remove it).
// Google can reuse the Calendars and apps keys: the secret is read from Google Settings on save and never shown.
// Remove asks first; a change that would leave no way in is refused here and on the server.
import { computed, ref, watch } from 'vue'
import { __ } from '@/i18n'
import { UiAlertDialog, UiButton, UiDialog, UiForm, UiInput, UiLink, UiRadioGroup, UiSkeleton } from '@/components/ui'
import { errorMessage } from '@/lib/errors'
import CopyAddress from './CopyAddress.vue'
import { providerLabel, type LoginKey } from './guard'
import { providerInfo, redirectAddress, type ProviderKind } from './providers'
import { checkChange, getGoogleSecret, getProviderDefaults, insertKey, records, refusedSave, removeKey, saveKey } from './records'
import { signUpChoice, signUpOptions, signUpValue } from './signUps'

const props = defineProps<{ open: boolean; kind: ProviderKind; editing?: LoginKey | null }>()
const emit = defineEmits<{ 'update:open': [boolean]; saved: [string]; removed: [string] }>()

const info = computed(() => providerInfo(props.kind)!)
const isEdit = computed(() => !!props.editing)
const defaults = ref<Record<string, any> | null>(null)
const loadError = ref('')
const form = ref({ keys: 'other', client_id: '', client_secret: '', base_url: '', label: '', sign_ups: 'main' })
const errors = ref<Record<string, string>>({})
const formError = ref('')
const saving = ref(false)
const removeOpen = ref(false)
const removing = ref(false)

const canReuse = computed(() => props.kind === 'Google' && !!records.googleClientId)
const usesCalendarKeys = computed(() => canReuse.value && form.value.keys === 'calendar')
const redirect = computed(() => redirectAddress(props.editing?.redirect_url || defaults.value?.redirect_url))
const hasSecret = computed(() => !!props.editing?.client_secret)
const title = computed(() => __('{0} sign-in', [props.editing ? providerLabel(props.editing) : props.kind]))
const buttonName = computed(() => (info.value.relabel && form.value.label.trim()) || props.kind)

async function start() {
  errors.value = {}
  formError.value = ''
  loadError.value = ''
  const key = props.editing
  form.value = {
    keys: canReuse.value && (!key || key.client_id === records.googleClientId) ? 'calendar' : 'other',
    client_id: key?.client_id || '',
    client_secret: '',
    base_url: key?.base_url || '',
    label: key?.provider_name || props.kind,
    sign_ups: signUpChoice(key?.sign_ups),
  }
  if (key) return
  defaults.value = null
  try {
    defaults.value = await getProviderDefaults(props.kind)
    if (info.value.baseUrl === 'filled') form.value.base_url = defaults.value?.base_url || ''
  } catch (error) {
    loadError.value = errorMessage(error)
  }
}
watch(
  () => props.open,
  (open) => open && start(),
  { immediate: true },
)

const HTTPS = /^https:\/\/[^\s/]+\.[^\s]+$/
function check(): Record<string, string> {
  const values = form.value
  const out: Record<string, string> = {}
  if (!usesCalendarKeys.value && !values.client_id.trim()) out.client_id = __('Enter the client ID.')
  if (!usesCalendarKeys.value && !isEdit.value && !values.client_secret.trim()) out.client_secret = __('Enter the client secret.')
  if (info.value.baseUrl !== 'none' && !HTTPS.test(values.base_url.trim().replace(/\/$/, ''))) out.base_url = __('Enter an address that starts with https://.')
  if (info.value.relabel && !values.label.trim()) out.label = __('Enter the name on the button.')
  return out
}

async function keyValues(): Promise<Partial<LoginKey>> {
  const values = form.value
  const out: Partial<LoginKey> = { sign_ups: signUpValue(values.sign_ups) }
  if (usesCalendarKeys.value) {
    out.client_id = records.googleClientId
    out.client_secret = await getGoogleSecret()
  } else {
    out.client_id = values.client_id.trim()
    if (values.client_secret.trim()) out.client_secret = values.client_secret.trim()
  }
  if (info.value.baseUrl !== 'none') out.base_url = values.base_url.trim().replace(/\/$/, '')
  return out
}

const FIELD_ERRORS: Record<string, [string, () => string]> = {
  ClientIDNotSetError: ['client_id', () => __('Enter the client ID.')],
  ClientSecretNotSetError: ['client_secret', () => __('Enter the client secret.')],
  BaseUrlNotSetError: ['base_url', () => __('Enter the base address.')],
}

async function showFailure(error: unknown) {
  const excType = (error as { exc_type?: string })?.exc_type || ''
  const field = FIELD_ERRORS[excType]
  if (field) errors.value = { [field[0]]: field[1]() }
  else if (excType === 'DuplicateEntryError') formError.value = __('{0} sign-in is already added. Close this and edit it in the list.', [props.kind])
  else formError.value = (await refusedSave(error)) || errorMessage(error)
}

async function save() {
  errors.value = check()
  formError.value = ''
  if (Object.keys(errors.value).length) return
  saving.value = true
  try {
    const values = await keyValues()
    if (props.editing) {
      if (info.value.relabel) values.provider_name = form.value.label.trim()
      const verdict = await checkChange({ kind: 'provider', name: props.editing.name, values })
      if (!verdict.ok) {
        formError.value = verdict.text
        return
      }
      await saveKey(props.editing.name, values)
    } else {
      const key = await insertKey({ ...defaults.value, ...values, social_login_provider: props.kind, provider_name: props.kind, enable_social_login: 1 })
      // the record name stays `keycloak` (Frappe's callback reads it); only the button label changes
      if (info.value.relabel && buttonName.value !== props.kind) await saveKey(key.name, { provider_name: buttonName.value })
    }
    emit('saved', buttonName.value)
    emit('update:open', false)
  } catch (error) {
    await showFailure(error)
  } finally {
    saving.value = false
  }
}

async function askRemove() {
  if (!props.editing) return
  formError.value = ''
  const verdict = await checkChange({ kind: 'remove', name: props.editing.name })
  if (verdict.ok) removeOpen.value = true
  else formError.value = verdict.text
}
async function remove() {
  if (!props.editing) return
  removing.value = true
  try {
    await removeKey(props.editing.name)
    removeOpen.value = false
    emit('removed', providerLabel(props.editing))
    emit('update:open', false)
  } catch (error) {
    removeOpen.value = false
    await showFailure(error)
  } finally {
    removing.value = false
  }
}

const keyChoices = computed(() => [
  { value: 'calendar', label: __('Use the Google keys from Calendars and apps'), testid: 'pd-keys-calendar' },
  { value: 'other', label: __('Use other Google keys'), testid: 'pd-keys-other' },
])
const newPeople = computed(() => signUpOptions(records.signup))
</script>

<template>
  <UiDialog
    :open="open"
    size="lg"
    :title="title"
    :description="__('The sign-in page then shows Continue with {0}.', [buttonName])"
    data-testid="provider-dialog"
    @update:open="(value: boolean) => emit('update:open', value)"
  >
    <div v-if="!isEdit && !defaults && !loadError" class="grid gap-4" aria-hidden="true">
      <UiSkeleton :rows="4" :announce="false" />
    </div>
    <div v-else-if="loadError" class="grid gap-3" data-testid="pd-load-error">
      <p role="alert" class="text-sm font-medium text-danger">{{ loadError }}</p>
      <div><UiButton :label="__('Try again')" @click="start" /></div>
    </div>
    <UiForm v-else :errors="errors" :summary="false" class="grid gap-5" autocomplete="off" data-testid="provider-form" @submit="save">
      <UiRadioGroup v-if="canReuse" v-model="form.keys" :options="keyChoices" :label="__('Keys')" data-testid="pd-keys" />
      <div v-if="info.relabel || info.baseUrl !== 'none'" class="grid gap-5 sm:grid-cols-2">
        <UiInput
          v-if="info.relabel"
          v-model="form.label"
          name="label"
          :label="__('Name on the button')"
          maxlength="60"
          :readonly="saving"
          data-testid="pd-label"
        />
        <UiInput
          v-if="info.baseUrl !== 'none'"
          v-model="form.base_url"
          name="base_url"
          :label="__('Base address')"
          :help="info.baseUrl === 'typed' ? __('For example https://sso.example.com/realms/acme') : undefined"
          spellcheck="false"
          inputmode="url"
          :readonly="saving"
          data-testid="pd-base-url"
        />
      </div>
      <div v-if="!usesCalendarKeys" class="grid gap-5 sm:grid-cols-2">
        <UiInput v-model="form.client_id" name="client_id" :label="__('Client ID')" spellcheck="false" :readonly="saving" data-testid="pd-client-id" />
        <UiInput
          v-model="form.client_secret"
          name="client_secret"
          type="password"
          :label="__('Client secret')"
          :optional="hasSecret"
          :help="hasSecret ? __('A secret is saved. Type a new one only to replace it.') : __('It is never shown again after you save.')"
          spellcheck="false"
          autocomplete="new-password"
          :readonly="saving"
          data-testid="pd-client-secret"
        />
      </div>
      <div class="grid gap-1">
        <CopyAddress
          v-if="redirect"
          :label="__('Redirect address to add in {0}', [kind === 'Google' ? 'Google Cloud' : kind])"
          :value="redirect"
          :help="kind === 'Google' ? __('Add it under Authorized redirect URIs of the same OAuth client.') : __('Add it as the redirect address of the app you made there.')"
          testid="pd-redirect"
        />
        <UiLink :href="info.guide" external standalone class="text-sm" data-testid="pd-guide">{{ __('How to set up {0} sign-in', [kind]) }}</UiLink>
      </div>
      <UiRadioGroup v-model="form.sign_ups" :options="newPeople" :label="__('New people can create an account with {0}', [buttonName])" data-testid="pd-sign-ups" />
      <p v-if="formError" role="alert" class="text-sm font-medium text-danger" data-testid="pd-error">{{ formError }}</p>
      <div class="flex flex-wrap items-center gap-2">
        <UiButton v-if="isEdit" variant="danger" :label="__('Remove')" :disabled="saving" data-testid="pd-remove" @click="askRemove" />
        <div class="ms-auto flex gap-2">
          <UiButton :label="__('Cancel')" :disabled="saving" data-testid="pd-cancel" @click="emit('update:open', false)" />
          <UiButton type="submit" variant="primary" :label="isEdit ? __('Save') : __('Save and turn on')" :loading="saving" data-testid="pd-save" />
        </div>
      </div>
    </UiForm>

    <UiAlertDialog
      v-model:open="removeOpen"
      :title="__('Remove {0} sign-in?', [editing ? editing.provider_name || editing.name : kind])"
      :description="__('The sign-in page stops showing it. People who signed in with it keep their account and can use another way in.')"
      :confirm-label="__('Remove')"
      :cancel-label="__('Keep it')"
      :loading="removing"
      confirm-testid="pd-remove-confirm"
      data-testid="pd-remove-dialog"
      @confirm="remove"
    />
  </UiDialog>
</template>
