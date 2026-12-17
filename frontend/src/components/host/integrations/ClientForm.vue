<script setup lang="ts">
// The Google key form (ux spec 44 section 6.9 "Key dialog"; plan 40 D-06). Shown to System Managers only:
// the page opens it in KeysDialog, and the server refuses anyone else (integrations.save_google_client). The client ID
// is shown (it is public); the secret is write-only and always starts empty. The setup links of PR #3 and the redirect
// addresses to register sit inside the form.
// After Save the parent closes the dialog and the card shows its new state; no toast (ux spec 44 section 10, row 5).
// #45: when the site's "Sign in with Google" already has a client (card.sign_in_client_id), the form offers it first.
// The server copies that client (integrations.use_sign_in_google_client): its secret never reaches the browser. The
// redirect addresses below still have to be registered on it, and its project needs the Calendar and Gmail APIs.
import { computed, ref } from 'vue'
import { __ } from '@/i18n'
import { UiButton, UiForm, UiInput } from '@/components/ui'
import { api, ApiError } from '@/api'
import { errorMessage } from '@/lib/errors'
import type { Card } from './state'
import SetupLinks from './SetupLinks.vue'
import RedirectUris from './RedirectUris.vue'

const props = defineProps<{ card: Card }>()
const emit = defineEmits<{ saved: [Card]; cancel: [] }>()

const clientId = ref(props.card.client_id || '')
const clientSecret = ref('')
const saving = ref(false)
const error = ref('')
const saveError = ref<unknown>(null)
const saved = computed(() => props.card.state !== 'not_configured')
const signInClient = computed(() => (props.card.state === 'not_configured' && props.card.sign_in_client_id) || '')
const reusing = ref(false)

async function useSignInKeys() {
  error.value = ''
  saveError.value = null
  reusing.value = true
  try {
    emit('saved', await api.post<Card>('integrations.use_sign_in_google_client', {}))
  } catch (e) {
    error.value = errorMessage(e)
  } finally {
    reusing.value = false
  }
}
const secretHelp = computed(() =>
  [saved.value ? __('A secret is saved. Type a new one to replace it.') : '', __('The secret is write-only. It is never shown again after you save.')]
    .filter(Boolean)
    .join(' '),
)

async function save() {
  error.value = ''
  saveError.value = null
  if (!clientId.value.trim() || !clientSecret.value.trim()) {
    error.value = __('Enter both the client ID and the client secret.')
    return
  }
  saving.value = true
  try {
    const card = await api.post<Card>('integrations.save_google_client', {
      client_id: clientId.value.trim(),
      client_secret: clientSecret.value.trim(),
    })
    clientId.value = card?.client_id || clientId.value
    clientSecret.value = ''
    emit('saved', card)
  } catch (e) {
    // A refusal that names a field shows by that field (UiForm); anything else shows under the fields.
    const named = e instanceof ApiError && e.data?.fields && Object.keys(e.data.fields).length > 0
    if (named) saveError.value = e
    else error.value = errorMessage(e)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <UiForm :summary="false" :server-error="saveError" class="grid gap-4" autocomplete="off" :data-testid="'client-form-' + card.provider" @submit="save">
    <section v-if="signInClient" class="grid gap-3 rounded-surface bg-sunk p-4" data-testid="sign-in-keys">
      <h3 class="text-sm font-semibold text-ink">{{ __('Use the keys of Google sign-in') }}</h3>
      <p class="text-sm text-ink-2">
        {{ __('People already sign in to this site with Google, through the client {0}. The same client can serve Calendar, Meet and Gmail.', [signInClient]) }}
      </p>
      <p class="text-sm text-ink-2">
        {{ __('In Google Cloud, register the redirect addresses below on that client, and turn on the Google Calendar API and the Gmail API in its project. Then hosts can connect.') }}
      </p>
      <div>
        <UiButton variant="primary" :label="__('Use these keys')" :loading="reusing" :disabled="saving" data-testid="use-sign-in-keys" @click="useSignInKeys" />
      </div>
    </section>
    <h3 v-if="signInClient" class="text-sm font-semibold text-ink">{{ __('Or enter other keys') }}</h3>
    <SetupLinks :provider="card.provider" />
    <UiInput v-model="clientId" name="client_id" :label="__('Client ID')" autocomplete="off" spellcheck="false" data-testid="client-id" />
    <UiInput v-model="clientSecret" name="client_secret" type="password" :label="__('Client secret')" :help="secretHelp" autocomplete="new-password" spellcheck="false" data-testid="client-secret" />
    <RedirectUris
      :uris="card.redirect_uris || []"
      :heading="__('Redirect addresses to register in Google Cloud')"
      :help="__('Register all of them on the same OAuth client.')"
    />
    <p v-if="error" role="alert" class="text-sm font-medium text-danger" data-testid="client-error">
      <span class="lucide-circle-alert me-1.5 inline-block size-4 align-[-3px]" aria-hidden="true"></span>{{ error }}
    </p>
    <div class="flex flex-wrap items-center justify-end gap-2">
      <UiButton :label="__('Cancel')" data-testid="client-cancel" @click="emit('cancel')" />
      <UiButton type="submit" :variant="signInClient ? 'secondary' : 'primary'" :label="__('Save keys')" :loading="saving" :disabled="reusing" data-testid="client-save" />
    </div>
  </UiForm>
</template>
