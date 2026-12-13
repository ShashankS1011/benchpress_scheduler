<script setup lang="ts">
// A Custom sign-in provider as a page in the Settings pane (design.md §5.4): eleven values are too many for a dialog
// on the Settings dialog. Left, the button and the keys; right, the provider's addresses. The redirect address is
// Frappe's callback for this record (`/api/method/frappe.integrations.oauth2_logins.custom/<name>`), built live from
// the name on the button and filled into `redirect_url`; Frappe names the record from that label, so it is fixed once
// saved. Paths that start with / add to the base address (`custom_base_url`). The screen checks what Frappe does not:
// https addresses, JSON objects and a user info address. Save bar pinned under the pane; leaving a changed page asks.
import { computed, onMounted, ref } from 'vue'
import PageHeader from '@/components/common/PageHeader.vue'
import { UiAlertDialog, UiButton, UiCollapsible, UiForm, UiInput, UiSelect, UiSkeleton, UiTextarea } from '@/components/ui'
import { __ } from '@/i18n'
import { errorMessage } from '@/lib/errors'
import CopyAddress from './CopyAddress.vue'
import PaneFoot from './PaneFoot.vue'
import { providerLabel, type LoginKey } from './guard'
import { useLeaveGuard } from './leaveGuard'
import { NAMED_PROVIDERS, customRedirectPath, redirectAddress, scrub } from './providers'
import { checkChange, getKeyDetails, insertKey, records, refusedSave, removeKey, saveKey } from './records'
import { signUpChoice, signUpOptions, signUpValue } from './signUps'

const props = defineProps<{ editing: LoginKey | null }>()

const FIELDS = ['provider_name', 'client_id', 'client_secret', 'sign_ups', 'base_url', 'authorize_url', 'access_token_url', 'api_endpoint', 'icon', 'auth_url_data', 'api_endpoint_args', 'user_id_property'] as const
type Field = (typeof FIELDS)[number]
type Form = Record<Field, string>

const empty = (): Form => Object.fromEntries(FIELDS.map((field) => [field, field === 'sign_ups' ? 'main' : ''])) as Form
const form = ref<Form>(empty())
const saved = ref<Form>(empty())
const loading = ref(!!props.editing)
const loadError = ref('')
const errors = ref<Record<string, string>>({})
const notSaved = ref('')
const saving = ref(false)
const moreOpen = ref(false)

const dirty = computed(() => FIELDS.some((field) => form.value[field] !== saved.value[field]))
const { discardOpen, requestLeave, discard, keepEditing, leave } = useLeaveGuard('way', dirty)

async function load() {
  if (!props.editing) return
  loading.value = true
  loadError.value = ''
  try {
    const doc = (await getKeyDetails(props.editing.name)) || {}
    const values = empty()
    for (const field of FIELDS) if (field !== 'client_secret') values[field] = doc[field] == null ? '' : String(doc[field])
    values.sign_ups = signUpChoice(doc.sign_ups)
    form.value = { ...values }
    saved.value = { ...values }
    moreOpen.value = !!(values.icon || values.auth_url_data || values.api_endpoint_args || values.user_id_property)
  } catch (error) {
    loadError.value = errorMessage(error)
  } finally {
    loading.value = false
  }
}
onMounted(load)

const label = computed(() => form.value.provider_name.trim())
const redirect = computed(() => {
  const path = props.editing?.redirect_url || (label.value ? customRedirectPath(label.value) : '')
  return redirectAddress(path)
})
const hasSecret = computed(() => !!props.editing?.client_secret)

const HTTPS = /^https:\/\/[^\s/]+\.[^\s]*$/
const LABEL = /^[\p{L}\p{N} ]+$/u
function checkAddress(value: string, path: boolean): string {
  if (!value) return ''
  if (path && value.startsWith('/')) return ''
  return HTTPS.test(value) ? '' : path ? __('Enter a path that starts with / or an address that starts with https://.') : __('Enter an address that starts with https://.')
}
function checkJson(value: string): string {
  if (!value.trim()) return ''
  try {
    const parsed = JSON.parse(value)
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? '' : __('Enter a JSON object, such as {"scope": "openid email"}.')
  } catch {
    return __('Enter a JSON object, such as {"scope": "openid email"}.')
  }
}
function check(): Record<string, string> {
  const values = form.value
  const out: Record<string, string> = {}
  if (!props.editing) {
    const name = scrub(label.value)
    if (!label.value) out.provider_name = __('Enter the name on the button.')
    else if (!LABEL.test(label.value)) out.provider_name = __('Use letters, digits and spaces only.')
    else if (NAMED_PROVIDERS.some((provider) => provider.name === name) || records.keys.some((key) => key.name === name)) {
      out.provider_name = __('A provider with this name is already added. Choose another name.')
    }
    if (!values.client_secret.trim()) out.client_secret = __('Enter the client secret.')
  }
  if (!values.client_id.trim()) out.client_id = __('Enter the client ID.')
  if (!values.base_url.trim()) out.base_url = __('Enter the base address.')
  else if (checkAddress(values.base_url.trim(), false)) out.base_url = checkAddress(values.base_url.trim(), false)
  for (const field of ['authorize_url', 'access_token_url', 'api_endpoint'] as const) {
    const value = values[field].trim()
    out[field] = value ? checkAddress(value, true) : __('Enter this address.')
    if (!out[field]) delete out[field]
  }
  if (values.icon.trim() && checkAddress(values.icon.trim(), true)) out.icon = checkAddress(values.icon.trim(), true)
  for (const field of ['auth_url_data', 'api_endpoint_args'] as const) if (checkJson(values[field])) out[field] = checkJson(values[field])
  if (Object.keys(out).some((field) => ['icon', 'auth_url_data', 'api_endpoint_args'].includes(field))) moreOpen.value = true
  return out
}

function values(): Partial<LoginKey> & Record<string, any> {
  const typed = form.value
  const trimmed = (field: Field) => typed[field].trim()
  const out: Record<string, any> = {
    client_id: trimmed('client_id'),
    sign_ups: signUpValue(typed.sign_ups),
    base_url: trimmed('base_url').replace(/\/$/, ''),
    authorize_url: trimmed('authorize_url'),
    access_token_url: trimmed('access_token_url'),
    api_endpoint: trimmed('api_endpoint'),
    icon: trimmed('icon'),
    auth_url_data: trimmed('auth_url_data'),
    api_endpoint_args: trimmed('api_endpoint_args'),
    user_id_property: trimmed('user_id_property'),
  }
  out.custom_base_url = ['authorize_url', 'access_token_url', 'api_endpoint'].some((field) => String(out[field]).startsWith('/')) ? 1 : 0
  if (trimmed('client_secret')) out.client_secret = trimmed('client_secret')
  return out
}

const FIELD_ERRORS: Record<string, [Field, () => string]> = {
  BaseUrlNotSetError: ['base_url', () => __('Enter the base address.')],
  AuthorizeUrlNotSetError: ['authorize_url', () => __('Enter this address.')],
  AccessTokenUrlNotSetError: ['access_token_url', () => __('Enter this address.')],
  ClientIDNotSetError: ['client_id', () => __('Enter the client ID.')],
  ClientSecretNotSetError: ['client_secret', () => __('Enter the client secret.')],
  DuplicateEntryError: ['provider_name', () => __('A provider with this name is already added. Choose another name.')],
}

async function showFailure(error: unknown) {
  const field = FIELD_ERRORS[(error as { exc_type?: string })?.exc_type || '']
  if (field) errors.value = { [field[0]]: field[1]() }
  else notSaved.value = (await refusedSave(error)) || errorMessage(error)
}

async function save() {
  notSaved.value = ''
  errors.value = check()
  if (Object.keys(errors.value).length) return
  saving.value = true
  try {
    const changes = values()
    if (props.editing) {
      const verdict = await checkChange({ kind: 'provider', name: props.editing.name, values: changes })
      if (!verdict.ok) {
        notSaved.value = verdict.text
        return
      }
      await saveKey(props.editing.name, changes)
    } else {
      await insertKey({
        ...changes,
        social_login_provider: 'Custom',
        provider_name: label.value,
        redirect_url: customRedirectPath(label.value),
        enable_social_login: 1,
      })
    }
    saved.value = { ...form.value }
    leave()
  } catch (error) {
    await showFailure(error)
  } finally {
    saving.value = false
  }
}

const removeOpen = ref(false)
const removing = ref(false)
async function askRemove() {
  if (!props.editing) return
  notSaved.value = ''
  const verdict = await checkChange({ kind: 'remove', name: props.editing.name })
  if (verdict.ok) removeOpen.value = true
  else notSaved.value = verdict.text
}
async function remove() {
  if (!props.editing) return
  removing.value = true
  try {
    await removeKey(props.editing.name)
    removeOpen.value = false
    saved.value = { ...form.value }
    leave()
  } catch (error) {
    removeOpen.value = false
    await showFailure(error)
  } finally {
    removing.value = false
  }
}

const signUps = computed(() => signUpOptions(records.signup))
const title = computed(() => (props.editing ? providerLabel(props.editing) : __('New custom provider')))
const H2 = 'text-md font-semibold text-ink'
</script>

<template>
  <div data-testid="custom-provider-page">
    <PageHeader
      :title="title"
      :subtitle="__('For a sign-in service that is not in the list. Your provider\'s admin has these values.')"
      :back="{ label: __('Sign-in'), testid: 'cp-back' }"
      @back="requestLeave"
    />
    <div v-if="loading" aria-hidden="true"><UiSkeleton :rows="6" :announce="false" /></div>
    <div v-else-if="loadError" class="grid gap-3">
      <p role="alert" class="text-sm font-medium text-danger">{{ loadError }}</p>
      <div><UiButton :label="__('Try again')" @click="load" /></div>
    </div>
    <UiForm v-else :errors="errors" :summary="false" class="grid gap-8" autocomplete="off" data-testid="custom-provider-form" @submit="save">
      <div class="grid gap-8 md:grid-cols-2">
        <section class="grid content-start gap-5" aria-labelledby="cp-keys-h">
          <h2 id="cp-keys-h" :class="H2">{{ __('The button and the keys') }}</h2>
          <UiInput
            v-model="form.provider_name"
            name="provider_name"
            :label="__('Name on the button')"
            :help="editing ? __('Fixed once saved: the redirect address is made from it.') : label ? __('The sign-in page shows Continue with {0}.', [label]) : undefined"
            :readonly="!!editing || saving"
            maxlength="60"
            data-testid="cp-label"
          />
          <UiInput v-model="form.client_id" name="client_id" :label="__('Client ID')" spellcheck="false" :readonly="saving" data-testid="cp-client-id" />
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
            data-testid="cp-client-secret"
          />
          <UiSelect v-model="form.sign_ups" :options="signUps" :label="__('New people can create an account')" data-testid="cp-sign-ups" />
        </section>
        <section class="grid content-start gap-5" aria-labelledby="cp-addresses-h">
          <h2 id="cp-addresses-h" :class="H2">{{ __('The provider\'s addresses') }}</h2>
          <UiInput v-model="form.base_url" name="base_url" :label="__('Base address')" spellcheck="false" inputmode="url" :readonly="saving" data-testid="cp-base-url" />
          <UiInput v-model="form.authorize_url" name="authorize_url" :label="__('Sign-in page (authorize)')" spellcheck="false" :readonly="saving" data-testid="cp-authorize" />
          <UiInput v-model="form.access_token_url" name="access_token_url" :label="__('Token address')" spellcheck="false" :readonly="saving" data-testid="cp-token" />
          <UiInput
            v-model="form.api_endpoint"
            name="api_endpoint"
            :label="__('User info address')"
            :help="__('Paths start with / and add to the base address.')"
            spellcheck="false"
            :readonly="saving"
            data-testid="cp-userinfo"
          />
        </section>
      </div>
      <CopyAddress
        v-if="redirect"
        :label="__('Redirect address to register at the provider')"
        :value="redirect"
        :help="editing ? undefined : __('Made from the name on the button, which is fixed once saved.')"
        testid="cp-redirect"
      />
      <UiCollapsible v-model:open="moreOpen" :label="__('More settings')" data-testid="cp-more" content-testid="cp-more-fields">
        <div class="mt-4 grid gap-5 md:grid-cols-2">
          <UiInput v-model="form.icon" name="icon" :label="__('Icon address')" optional spellcheck="false" :readonly="saving" data-testid="cp-icon" />
          <UiInput v-model="form.user_id_property" name="user_id_property" :label="__('User ID field')" optional spellcheck="false" :readonly="saving" data-testid="cp-user-id" />
          <UiTextarea
            v-model="form.auth_url_data"
            name="auth_url_data"
            :label="__('Extra sign-in parameters (JSON)')"
            optional
            :rows="3"
            spellcheck="false"
            class="font-mono text-xs"
            data-testid="cp-auth-data"
          />
          <UiTextarea
            v-model="form.api_endpoint_args"
            name="api_endpoint_args"
            :label="__('Extra user info parameters (JSON)')"
            optional
            :rows="3"
            spellcheck="false"
            class="font-mono text-xs"
            data-testid="cp-endpoint-args"
          />
        </div>
      </UiCollapsible>
    </UiForm>

    <PaneFoot data-testid="cp-actions">
      <template #status>
        <p v-if="notSaved" role="alert" class="text-sm font-medium text-danger" data-testid="cp-not-saved">{{ notSaved }}</p>
      </template>
      <UiButton v-if="editing" variant="danger" :label="__('Remove')" :disabled="saving" data-testid="cp-remove" @click="askRemove" />
      <UiButton :label="__('Cancel')" :disabled="saving" data-testid="cp-cancel" @click="requestLeave" />
      <UiButton
        variant="primary"
        :label="editing ? __('Save') : __('Save and turn on')"
        :loading="saving"
        :disabled="loading || !!loadError"
        class="flex-1 sm:flex-none"
        data-testid="cp-save"
        @click="save"
      />
    </PaneFoot>

    <UiAlertDialog
      v-model:open="discardOpen"
      :title="__('Discard your changes?')"
      :description="__('Your changes to this provider are lost.')"
      :confirm-label="__('Discard changes')"
      :cancel-label="__('Keep editing')"
      confirm-testid="cp-discard-confirm"
      data-testid="cp-discard-dialog"
      @confirm="discard"
      @cancel="keepEditing"
    />
    <UiAlertDialog
      v-model:open="removeOpen"
      :title="__('Remove {0}?', [title])"
      :description="__('The sign-in page stops showing it. People who signed in with it keep their account and can use another way in.')"
      :confirm-label="__('Remove')"
      :cancel-label="__('Keep it')"
      :loading="removing"
      confirm-testid="cp-remove-confirm"
      data-testid="cp-remove-dialog"
      @confirm="remove"
    />
  </div>
</template>
