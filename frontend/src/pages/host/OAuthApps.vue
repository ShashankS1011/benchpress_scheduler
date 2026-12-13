<script setup lang="ts">
// Settings › Sign-in for other apps (design.md §5.5): OAuth clients, the other direction from Sign-in (this site signs
// people in to another app). Most sites never use it, so empty is the normal state. The list names each app (its page
// is `&app=<client id>`), its client ID and first redirect address; an app that registered itself carries a badge.
// Under it, "Let apps register themselves" (OAuth Settings, turned off by a patch; owner, 12 Dec 2026) and the
// addresses an app developer asks for. Benchpress staff only (lib/settings.ts `staff`): OAuth Client is System Manager's.
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import PageHeader from '@/components/common/PageHeader.vue'
import { UiAlertDialog, UiBadge, UiButton, UiCollapsible, UiDataState, UiEmptyState, UiLink, UiSkeleton, UiSwitch, UiTable, UiVisuallyHidden, failureState } from '@/components/ui'
import type { UiDataStatus } from '@/components/ui/types'
import { __ } from '@/i18n'
import { errorMessage } from '@/lib/errors'
import CopyAddress from '@/components/host/signin/CopyAddress.vue'
import OAuthAppPage from '@/components/host/signin/OAuthAppPage.vue'
import { appList, deleteApp, developerAddresses, getSelfRegistration, saveSelfRegistration, type OAuthApp } from '@/components/host/signin/oauthRecords'

const route = useRoute()
const appParam = computed(() => (typeof route.query.app === 'string' && route.query.app ? route.query.app : null))

const apps = ref<OAuthApp[]>([])
const selfRegistration = ref(false)
const loading = ref(true)
const loadError = ref<unknown>(null)
const state = computed<UiDataStatus>(() => (loading.value ? 'loading' : loadError.value ? failureState(loadError.value) : apps.value.length ? 'ready' : 'empty'))

async function load() {
  loading.value = true
  loadError.value = null
  try {
    const [, registration] = await Promise.all([appList.reload(), getSelfRegistration()])
    apps.value = [...(appList.data || [])]
    selfRegistration.value = registration
  } catch (error) {
    loadError.value = error
  } finally {
    loading.value = false
  }
}
onMounted(load)

const appTo = (name: string) => ({ path: route.path, query: { ...route.query, app: name } })
const newTo = computed(() => appTo('new'))
const columns = computed(() => [
  { key: 'app_name', label: __('App'), primary: true },
  { key: 'name', label: __('Client ID') },
  { key: 'default_redirect_uri', label: __('Redirect address') },
  { key: 'actions', label: '', action: true },
])
const shortAddress = (uri?: string | null) => String(uri || '').replace(/^https?:\/\//, '')

const switching = ref(false)
const note = ref('')
const switchError = ref('')
async function flipRegistration(on: boolean) {
  note.value = ''
  switchError.value = ''
  switching.value = true
  try {
    await saveSelfRegistration(on)
    selfRegistration.value = on
    note.value = __('Saved')
  } catch (error) {
    switchError.value = errorMessage(error)
  } finally {
    switching.value = false
  }
}

const deleting = ref<OAuthApp | null>(null)
const deleteBusy = ref(false)
const deleteError = ref('')
const deleteOpen = computed({
  get: () => !!deleting.value,
  set: (open: boolean) => {
    if (!open) deleting.value = null
  },
})
async function confirmDelete() {
  if (!deleting.value) return
  deleteBusy.value = true
  deleteError.value = ''
  try {
    await deleteApp(deleting.value.name)
    apps.value = apps.value.filter((app) => app.name !== deleting.value?.name)
    deleting.value = null
  } catch (error) {
    deleteError.value = errorMessage(error)
  } finally {
    deleteBusy.value = false
  }
}
const addresses = developerAddresses()
</script>

<template>
  <div data-testid="page-oauth-apps">
    <OAuthAppPage v-if="appParam" :key="appParam" :name="appParam === 'new' ? null : appParam" @changed="load" />
    <template v-else>
      <PageHeader
        :title="__('Sign-in for other apps')"
        :subtitle="__('Let another app, such as your intranet, sign people in with their account on this site (OAuth). Most sites never need this.')"
      >
        <template v-if="state === 'ready'" #actions>
          <UiButton :to="newTo" icon="lucide-plus" :label="__('Add an app')" data-testid="oauth-add" />
        </template>
      </PageHeader>

      <div class="grid gap-8">
        <UiDataState :state="state" :label="__('Apps')" data-testid="oauth-state" @retry="load">
          <template #loading>
            <UiVisuallyHidden>{{ __('Loading {0}', [__('Apps')]) }}</UiVisuallyHidden>
            <UiSkeleton :rows="3" height="h-10" :delay="1000" :announce="false" aria-hidden="true" />
          </template>
          <template #empty>
            <UiEmptyState icon="lucide-code" :title="__('No app signs in here yet')" :panel="false" data-testid="oauth-empty">
              {{ __("Add one when an app's developer asks for a client ID and secret.") }}
              <template #actions><UiButton :to="newTo" variant="primary" icon="lucide-plus" :label="__('Add an app')" data-testid="oauth-empty-add" /></template>
            </UiEmptyState>
          </template>
          <UiTable :columns="columns" :rows="apps" row-key="name" :caption="__('Apps that sign people in here')" :row-testid="(row: OAuthApp) => 'oauth-row-' + row.name">
            <template #cell-app_name="{ row }">
              <span class="inline-flex flex-wrap items-center gap-2">
                <UiLink :to="appTo(row.name)" standalone :data-testid="'oauth-open-' + row.name">{{ row.app_name || row.name }}</UiLink>
                <UiBadge v-if="row.owner === 'Guest'" tone="neutral" :label="__('Registered itself')" />
              </span>
            </template>
            <template #cell-name="{ row }"><span class="font-mono text-xs">{{ row.name }}</span></template>
            <template #cell-default_redirect_uri="{ row }"><span class="break-all">{{ shortAddress(row.default_redirect_uri) }}</span></template>
            <template #cell-actions="{ row }">
              <UiButton
                size="sm"
                variant="quiet"
                icon="lucide-trash-2"
                :aria-label="__('Delete {0}', [row.app_name || row.name])"
                :data-testid="'oauth-delete-' + row.name"
                @click="deleting = row"
              />
            </template>
          </UiTable>
        </UiDataState>

        <div v-if="state === 'ready' || state === 'empty'" class="grid gap-2">
          <UiSwitch
            :model-value="selfRegistration"
            :disabled="switching"
            :label="__('Let apps register themselves')"
            :help="__('Off: only apps added here can sign people in. On: any app can add itself, signed out (OAuth dynamic client registration).')"
            data-testid="sw-self-registration"
            @update:model-value="flipRegistration"
          />
          <p class="text-sm text-ink-2" :class="note ? '' : 'sr-only'" role="status" data-testid="oauth-saved">{{ note }}</p>
          <p v-if="switchError" role="alert" class="text-sm font-medium text-danger">{{ switchError }}</p>
        </div>

        <UiCollapsible :label="__('Addresses for app developers')" data-testid="oauth-addresses" content-testid="oauth-addresses-list">
          <div class="mt-4 grid gap-4">
            <CopyAddress v-for="address in addresses" :key="address.key" :label="address.label" :value="address.value" :testid="'oauth-address-' + address.key" />
          </div>
        </UiCollapsible>
      </div>
    </template>

    <UiAlertDialog
      v-model:open="deleteOpen"
      :title="__('Delete {0}?', [deleting?.app_name || deleting?.name || ''])"
      :description="__('The app can no longer sign people in.')"
      :confirm-label="__('Delete app')"
      :cancel-label="__('Keep it')"
      :loading="deleteBusy"
      confirm-testid="oauth-delete-confirm"
      data-testid="oauth-delete-dialog"
      @confirm="confirmDelete"
    >
      <p v-if="deleteError" role="alert" class="text-sm font-medium text-danger">{{ deleteError }}</p>
    </UiAlertDialog>
  </div>
</template>
