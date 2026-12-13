<script setup lang="ts">
// Add or change an OAuth app as a page in the Settings pane (design.md §5.5): `&app=new` or `&app=<client id>`.
// Plain words over OAuth Client's fields: what the app may read (scopes: "openid email profile" and/or "all"), the
// grant type with its paired response type (Authorization code + Code, Implicit + Token), skipping the "Allow this
// app?" question, and who may sign in (allowed_roles: Frappe's default, Desk User, shuts Scheduler hosts and admins
// out, so new apps get Scheduler Host, Scheduler Admin and System Manager; owner, 12 Dec 2026). The secret is made
// in the browser, sent on Create or New secret, and shown once; it is never read back.
import { computed, onMounted, ref, watch } from 'vue'
import PageHeader from '@/components/common/PageHeader.vue'
import { UiAlertDialog, UiButton, UiCheckbox, UiForm, UiInput, UiRadioGroup, UiSelect, UiSkeleton, UiSwitch, UiTextarea } from '@/components/ui'
import { __ } from '@/i18n'
import { errorMessage } from '@/lib/errors'
import CopyAddress from './CopyAddress.vue'
import PaneFoot from './PaneFoot.vue'
import SecretOnceDialog from './SecretOnceDialog.vue'
import { useLeaveGuard } from './leaveGuard'
import { SCHEDULER_ROLES, deleteApp, getApp, insertApp, newSecret, saveApp, type OAuthAppDetails } from './oauthRecords'

const props = defineProps<{ name: string | null }>()
const emit = defineEmits<{ changed: [] }>()

const IDENTITY = ['openid', 'email', 'profile']
interface Form {
  app_name: string
  redirect_uris: string
  default_redirect_uri: string
  identity: boolean
  everything: boolean
  grant: string
  skip: boolean
  who: string
}
const blank = (): Form => ({ app_name: '', redirect_uris: '', default_redirect_uri: '', identity: true, everything: false, grant: 'code', skip: false, who: 'scheduler' })
const form = ref<Form>(blank())
const saved = ref<Form>(blank())
const app = ref<OAuthAppDetails | null>(null)
const otherScopes = ref<string[]>([])
const otherRoles = ref<string[] | null>(null)
const loading = ref(!!props.name)
const loadError = ref('')
const errors = ref<Record<string, string>>({})
const notSaved = ref('')
const saving = ref(false)
const secret = ref('')
const secretOpen = ref(false)

const dirty = computed(() => JSON.stringify(form.value) !== JSON.stringify(saved.value))
const { discardOpen, requestLeave, discard, keepEditing, leave } = useLeaveGuard('app', dirty)

function formFrom(doc: OAuthAppDetails): Form {
  const scopes = String(doc.scopes || '').split(/\s+/).filter(Boolean)
  otherScopes.value = scopes.filter((scope) => !IDENTITY.includes(scope) && scope !== 'all')
  const roles = [...doc.roles].sort()
  const scheduler = [...SCHEDULER_ROLES].sort()
  const who = roles.length === 1 && roles[0] === 'All' ? 'all' : JSON.stringify(roles) === JSON.stringify(scheduler) ? 'scheduler' : 'other'
  otherRoles.value = who === 'other' ? roles : null
  return {
    app_name: doc.app_name || '',
    redirect_uris: String(doc.redirect_uris || ''),
    default_redirect_uri: doc.default_redirect_uri || '',
    identity: scopes.includes('openid'),
    everything: scopes.includes('all'),
    grant: doc.grant_type === 'Implicit' ? 'implicit' : 'code',
    skip: !!Number(doc.skip_authorization),
    who,
  }
}

async function load() {
  if (!props.name) return
  loading.value = true
  loadError.value = ''
  try {
    app.value = await getApp(props.name)
    if (!app.value) loadError.value = __('This app is not here any more. It may have been deleted in another window.')
    else {
      form.value = formFrom(app.value)
      saved.value = { ...form.value }
    }
  } catch (error) {
    loadError.value = errorMessage(error)
  } finally {
    loading.value = false
  }
}
onMounted(load)

const uris = computed(() => [...new Set(form.value.redirect_uris.split('\n').map((line) => line.trim()).filter(Boolean))])
const defaultChoices = computed(() => uris.value.map((uri) => ({ label: uri, value: uri })))
// the default follows the first line until one of the lines is picked
watch(uris, (lines) => {
  if (!lines.includes(form.value.default_redirect_uri)) form.value.default_redirect_uri = lines[0] || ''
})

const LOCAL = /^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?(\/|$)/
function goodUri(uri: string) {
  return (/^https:\/\/[^\s/]+/.test(uri) || LOCAL.test(uri)) && !/\s/.test(uri)
}
function check(): Record<string, string> {
  const values = form.value
  const out: Record<string, string> = {}
  if (!values.app_name.trim()) out.app_name = __('Enter the app name.')
  if (!uris.value.length) out.redirect_uris = __('Enter at least one redirect address.')
  else if (uris.value.some((uri) => !goodUri(uri))) out.redirect_uris = __('Each address starts with https://, or http://localhost while the app is being built.')
  if (!uris.value.includes(values.default_redirect_uri)) out.default_redirect_uri = __('Pick one of the redirect addresses.')
  if (!values.identity && !values.everything && !otherScopes.value.length) out.scopes = __('Pick at least one.')
  return out
}

function values(): Record<string, any> {
  const typed = form.value
  const scopes = [...(typed.identity ? IDENTITY : []), ...(typed.everything ? ['all'] : []), ...otherScopes.value]
  const roles = typed.who === 'all' ? ['All'] : typed.who === 'scheduler' ? SCHEDULER_ROLES : otherRoles.value || SCHEDULER_ROLES
  return {
    app_name: typed.app_name.trim(),
    redirect_uris: uris.value.join('\n'),
    default_redirect_uri: typed.default_redirect_uri,
    scopes: scopes.join(' '),
    grant_type: typed.grant === 'implicit' ? 'Implicit' : 'Authorization Code',
    response_type: typed.grant === 'implicit' ? 'Token' : 'Code',
    skip_authorization: typed.skip ? 1 : 0,
    allowed_roles: roles.map((role) => ({ role })),
  }
}

async function save() {
  notSaved.value = ''
  errors.value = check()
  if (Object.keys(errors.value).length) return
  saving.value = true
  try {
    if (props.name) {
      await saveApp(props.name, values())
      saved.value = { ...form.value }
      emit('changed')
      leave()
    } else {
      const made = newSecret()
      const doc = await insertApp({ ...values(), client_secret: made })
      saved.value = { ...form.value }
      emit('changed')
      secret.value = made
      secretOpen.value = true
      createdName.value = String(doc?.name || '')
    }
  } catch (error) {
    notSaved.value = errorMessage(error)
  } finally {
    saving.value = false
  }
}

// After Create, "I have saved it" opens the new app's page (its client ID with Copy).
const createdName = ref('')
function secretClosed(open: boolean) {
  secretOpen.value = open
  if (open) return
  secret.value = ''
  if (createdName.value) leave({ app: createdName.value })
}

const rotateOpen = ref(false)
const rotating = ref(false)
async function rotate() {
  if (!props.name) return
  rotating.value = true
  try {
    const made = newSecret()
    await saveApp(props.name, { client_secret: made })
    rotateOpen.value = false
    secret.value = made
    secretOpen.value = true
  } catch (error) {
    rotateOpen.value = false
    notSaved.value = errorMessage(error)
  } finally {
    rotating.value = false
  }
}

const deleteOpen = ref(false)
const deleting = ref(false)
async function remove() {
  if (!props.name) return
  deleting.value = true
  try {
    await deleteApp(props.name)
    deleteOpen.value = false
    saved.value = { ...form.value }
    emit('changed')
    leave()
  } catch (error) {
    deleteOpen.value = false
    notSaved.value = errorMessage(error)
  } finally {
    deleting.value = false
  }
}

const grants = computed(() => [
  { value: 'code', label: __('Authorization code'), help: __('For almost every app.') },
  { value: 'implicit', label: __('Implicit'), help: __('Older apps that run only in the browser.') },
])
const whoChoices = computed(() => [
  { value: 'scheduler', label: __('Scheduler hosts and admins') },
  { value: 'all', label: __('Everyone with an account here') },
  ...(otherRoles.value ? [{ value: 'other', label: __('The roles set elsewhere: {0}', [otherRoles.value.join(', ')]) }] : []),
])
const title = computed(() => (props.name ? app.value?.app_name || props.name : __('New app')))
const H3 = 'text-sm font-medium text-ink'
</script>

<template>
  <div data-testid="oauth-app-page">
    <PageHeader :title="title" :back="{ label: __('Sign-in for other apps'), testid: 'oa-back' }" @back="requestLeave" />
    <div v-if="loading" aria-hidden="true"><UiSkeleton :rows="6" :announce="false" /></div>
    <div v-else-if="loadError" class="grid gap-3">
      <p role="alert" class="text-sm font-medium text-danger" data-testid="oa-load-error">{{ loadError }}</p>
      <div><UiButton :label="__('Try again')" @click="load" /></div>
    </div>
    <div v-else class="grid gap-8">
      <CopyAddress v-if="name" :label="__('Client ID')" :value="name" testid="oa-client-id" />
      <UiForm :errors="errors" :summary="false" class="grid gap-8 md:grid-cols-2" autocomplete="off" data-testid="oauth-app-form" @submit="save">
        <div class="grid content-start gap-5">
          <UiInput
            v-model="form.app_name"
            name="app_name"
            :label="__('App name')"
            :help="name ? undefined : __('The client ID and secret are made when you create the app.')"
            maxlength="140"
            :readonly="saving"
            data-testid="oa-name"
          />
          <UiTextarea
            v-model="form.redirect_uris"
            name="redirect_uris"
            :label="__('Redirect addresses')"
            :help="__('One per line.')"
            :rows="3"
            spellcheck="false"
            class="font-mono text-xs"
            data-testid="oa-uris"
          />
          <UiSelect
            v-model="form.default_redirect_uri"
            name="default_redirect_uri"
            :options="defaultChoices"
            :label="__('Default redirect address')"
            :placeholder="__('Pick one of the lines above')"
            :error="errors.default_redirect_uri"
            data-testid="oa-default-uri"
          />
        </div>
        <div class="grid content-start gap-6">
          <fieldset class="grid gap-3" aria-describedby="oa-scopes-error">
            <legend :class="H3" class="mb-2">{{ __('What the app may read') }}</legend>
            <UiCheckbox v-model="form.identity" :label="__('Who the person is: name and email')" help="openid, email, profile" data-testid="oa-scope-identity" />
            <UiCheckbox
              v-model="form.everything"
              :label="__('Everything the person can see and change')"
              :help="__('all. Only for your own company\'s apps.')"
              data-testid="oa-scope-all"
            />
            <p v-if="errors.scopes" id="oa-scopes-error" class="text-sm font-medium text-danger">{{ errors.scopes }}</p>
          </fieldset>
          <UiRadioGroup v-model="form.grant" :options="grants" :label="__('Grant type')" data-testid="oa-grant" />
          <UiSwitch v-model="form.skip" :label="__('Skip the \'Allow this app?\' question')" :help="__('Only for apps your company runs.')" data-testid="oa-skip" />
          <UiRadioGroup v-model="form.who" :options="whoChoices" :label="__('Who may sign in with it')" data-testid="oa-who" />
        </div>
      </UiForm>
    </div>

    <PaneFoot data-testid="oa-actions">
      <template #status>
        <p v-if="notSaved" role="alert" class="text-sm font-medium text-danger" data-testid="oa-not-saved">{{ notSaved }}</p>
      </template>
      <template v-if="name && app">
        <UiButton variant="danger" :label="__('Delete app')" :disabled="saving" data-testid="oa-delete" @click="deleteOpen = true" />
        <UiButton :label="__('New secret')" :disabled="saving" data-testid="oa-rotate" @click="rotateOpen = true" />
      </template>
      <UiButton :label="__('Cancel')" :disabled="saving" data-testid="oa-cancel" @click="requestLeave" />
      <UiButton
        variant="primary"
        :label="name ? __('Save') : __('Create app')"
        :loading="saving"
        :disabled="loading || !!loadError"
        class="flex-1 sm:flex-none"
        data-testid="oa-save"
        @click="save"
      />
    </PaneFoot>

    <SecretOnceDialog :open="secretOpen" :secret="secret" @update:open="secretClosed" />
    <UiAlertDialog
      v-model:open="rotateOpen"
      :title="__('Make a new secret?')"
      :description="__('The app stops working until it has the new secret.')"
      :confirm-label="__('New secret')"
      :cancel-label="__('Keep the old one')"
      :loading="rotating"
      confirm-testid="oa-rotate-confirm"
      data-testid="oa-rotate-dialog"
      @confirm="rotate"
    />
    <UiAlertDialog
      v-model:open="deleteOpen"
      :title="__('Delete {0}?', [title])"
      :description="__('The app can no longer sign people in.')"
      :confirm-label="__('Delete app')"
      :cancel-label="__('Keep it')"
      :loading="deleting"
      confirm-testid="oa-delete-confirm"
      data-testid="oa-delete-dialog"
      @confirm="remove"
    />
    <UiAlertDialog
      v-model:open="discardOpen"
      :title="__('Discard your changes?')"
      :description="__('Your changes to this app are lost.')"
      :confirm-label="__('Discard changes')"
      :cancel-label="__('Keep editing')"
      confirm-testid="oa-discard-confirm"
      data-testid="oa-discard-dialog"
      @confirm="discard"
      @cancel="keepEditing"
    />
  </div>
</template>
