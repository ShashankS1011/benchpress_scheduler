<script setup lang="ts">
// Settings › Sign-in (design.md Option C, §5.2 to §5.6; owner, 12 Dec 2026): the sign-in sentence, "Ways in" (one row
// per way with the lock-out guard) and New accounts. Benchpress staff only (lib/settings.ts `staff`): the records are
// System Manager's (Website Settings is Website Manager's, so its switch shows only to someone who may change it).
// A named provider's keys open in a short dialog; a Custom provider is a page in the pane (`&way=new&type=custom`,
// `&way=<name>`). Switches save at once with a polite "Saved"; a change that would leave no way in is refused under
// its row (records.checkChange), and turning password sign-in off asks first.
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '@/components/common/PageHeader.vue'
import { UiAlertDialog, UiButton, UiDataState, UiMenu, UiSkeleton, UiSwitch, UiTooltip, UiVisuallyHidden, failureState } from '@/components/ui'
import type { UiDataStatus, UiMenuGroup } from '@/components/ui/types'
import { __ } from '@/i18n'
import { errorMessage } from '@/lib/errors'
import { copyText } from '@/components/host/eventtype/clipboard'
import CustomProviderPage from '@/components/host/signin/CustomProviderPage.vue'
import ProviderDialog from '@/components/host/signin/ProviderDialog.vue'
import WaysList from '@/components/host/signin/WaysList.vue'
import { passwordOffText, type Change } from '@/components/host/signin/guard'
import { NAMED_PROVIDERS, type ProviderKind } from '@/components/host/signin/providers'
import { checkChange, loadAll, records, refusedSave, saveKey, saveSignup, saveSystem, waysState } from '@/components/host/signin/records'
import { wayRows, type WayRow } from '@/components/host/signin/rows'
import { signInSentence } from '@/components/host/signin/sentence'

const route = useRoute()
const router = useRouter()

const loading = ref(true)
const loadError = ref<unknown>(null)
const state = computed<UiDataStatus>(() => (loading.value ? 'loading' : loadError.value ? failureState(loadError.value) : 'ready'))
async function load() {
  loading.value = true
  loadError.value = null
  try {
    await loadAll()
  } catch (error) {
    loadError.value = error
  } finally {
    loading.value = false
  }
}
onMounted(load)

const wayParam = computed(() => (typeof route.query.way === 'string' && route.query.way ? route.query.way : null))
const customKey = computed(() => records.keys.find((key) => key.name === wayParam.value && key.social_login_provider === 'Custom') || null)
const showCustomPage = computed(() => (wayParam.value === 'new' && route.query.type === 'custom') || !!customKey.value)

const rows = computed(() => wayRows({ state: waysState(), signup: records.signup, googleClientId: records.googleClientId }))
const sentence = computed(() => signInSentence(waysState(), records.signup))

const busy = ref('')
const note = ref('')
const switchError = ref('')
const refusal = ref<{ key: string; text: string } | null>(null)
const wayOut = computed(() =>
  !records.emailLink ? { key: 'email_link', label: __('Turn on the email link') } : !records.password ? { key: 'password', label: __('Turn on password sign-in') } : null,
)

function changeFor(row: WayRow, on: boolean): Change | null {
  if (row.builtin === 'password') return { kind: 'password', on }
  if (row.builtin === 'email_link') return { kind: 'email_link', on }
  if (row.provider) return { kind: 'provider', name: row.provider.name, values: { enable_social_login: on ? 1 : 0 } }
  return null
}

async function apply(change: Change) {
  if (change.kind === 'password') await saveSystem({ disable_user_pass_login: change.on ? 0 : 1 })
  else if (change.kind === 'email_link') await saveSystem({ login_with_email_link: change.on ? 1 : 0 })
  else if (change.kind === 'provider') await saveKey(change.name, change.values)
  note.value = __('Saved')
}

const confirmOpen = ref(false)
const confirmText = ref('')
let pending: Change | null = null

async function toggle(row: WayRow, on: boolean) {
  note.value = ''
  switchError.value = ''
  refusal.value = null
  if (row.ready) return openDialog('Google', null)
  const change = changeFor(row, on)
  if (!change) return
  busy.value = row.key
  try {
    const verdict = await checkChange(change)
    if (!verdict.ok) refusal.value = { key: row.key, text: verdict.text }
    else if (verdict.confirm) {
      pending = change
      confirmText.value = passwordOffText(verdict.confirm)
      confirmOpen.value = true
    } else await apply(change)
  } catch (error) {
    const refused = await refusedSave(error)
    if (refused) refusal.value = { key: row.key, text: refused }
    else switchError.value = errorMessage(error)
  } finally {
    busy.value = ''
    if (refusal.value) keepFocus(row.key)
  }
}

/** A refused click keeps focus on its switch (it was disabled while the records were read again). */
async function keepFocus(key: string) {
  await nextTick()
  document.querySelector<HTMLElement>(`[data-testid="way-switch-${CSS.escape(key)}"]`)?.focus()
}

async function confirmPasswordOff() {
  if (!pending) return
  busy.value = 'password'
  try {
    await apply(pending)
    confirmOpen.value = false
  } catch (error) {
    confirmOpen.value = false
    const refused = await refusedSave(error)
    if (refused) refusal.value = { key: 'password', text: refused }
    else switchError.value = errorMessage(error)
  } finally {
    pending = null
    busy.value = ''
  }
}

function keepPassword() {
  pending = null
}

function takeWayOut(key: string) {
  const row = rows.value.find((candidate) => candidate.key === key)
  if (row) toggle(row, true)
}

// -- the key dialog of a named provider --
const dialogOpen = ref(false)
const dialogKind = ref<ProviderKind>('Google')
const dialogKey = ref<WayRow['provider'] | null>(null)
function openDialog(kind: ProviderKind, row: WayRow | null) {
  dialogKind.value = kind
  dialogKey.value = row?.provider || null
  dialogOpen.value = true
}
function edit(row: WayRow) {
  const key = row.provider
  if (!key) return
  if (key.social_login_provider === 'Custom') router.push({ path: route.path, query: { ...route.query, way: key.name } })
  else openDialog(key.social_login_provider as ProviderKind, row)
}
function afterDialog(words: string) {
  refusal.value = null
  note.value = words
}

const addGroups = computed<UiMenuGroup[]>(() => [
  {
    items: NAMED_PROVIDERS.filter((provider) => !records.keys.some((key) => key.name === provider.name)).map((provider) => ({
      label: provider.kind,
      testid: 'add-way-' + provider.name,
      onSelect: () => openDialog(provider.kind, null),
    })),
  },
  {
    items: [
      {
        label: __('Custom provider'),
        testid: 'add-way-custom',
        onSelect: () => router.push({ path: route.path, query: { ...route.query, way: 'new', type: 'custom' } }),
      },
    ],
  },
])

// -- the sign-in address, to open in a private window (a signed-in tab is sent on to Scheduler) --
const signInAddress = window.location.origin + '/login'
const copied = ref(false)
let copiedTimer: number | undefined
async function copyAddress() {
  window.clearTimeout(copiedTimer)
  copied.value = await copyText(signInAddress)
  if (copied.value) copiedTimer = window.setTimeout(() => (copied.value = false), 4000)
}

const signupBusy = ref(false)
const signupError = ref('')
async function flipSignup(on: boolean) {
  signupError.value = ''
  note.value = ''
  signupBusy.value = true
  try {
    await saveSignup(on)
    note.value = __('Saved')
  } catch (error) {
    signupError.value = errorMessage(error)
  } finally {
    signupBusy.value = false
  }
}
</script>

<template>
  <div data-testid="page-sign-in">
    <CustomProviderPage v-if="showCustomPage && state === 'ready'" :key="wayParam || 'new'" :editing="customKey" />
    <template v-else>
      <PageHeader :title="__('Sign-in')">
        <template #actions>
          <UiTooltip :text="__('Open it in a private window to see the page as a visitor does.')">
            <UiButton :icon="copied ? 'lucide-check' : 'lucide-copy'" :label="copied ? __('Copied') : __('Copy sign-in address')" data-testid="copy-sign-in" @click="copyAddress" />
          </UiTooltip>
        </template>
      </PageHeader>

      <UiDataState :state="state" :label="__('Sign-in settings')" data-testid="sign-in-state" @retry="load">
        <template #loading>
          <UiVisuallyHidden>{{ __('Loading {0}', [__('Sign-in')]) }}</UiVisuallyHidden>
          <div class="grid max-w-[45rem] gap-4" aria-hidden="true">
            <UiSkeleton :rows="1" height="h-12" :delay="1000" :announce="false" />
            <UiSkeleton :rows="4" height="h-12" :delay="1000" :announce="false" />
          </div>
        </template>

        <div class="grid gap-8">
          <p class="max-w-[65ch] text-sm text-ink" data-testid="sign-in-sentence">{{ sentence }}</p>

          <section class="grid gap-3" aria-labelledby="ways-in-h">
            <h2 id="ways-in-h" class="text-md font-semibold text-ink">{{ __('Ways in') }}</h2>
            <WaysList :rows="rows" :busy="busy" :refusal="refusal" :way-out="wayOut" @toggle="toggle" @edit="edit" @way-out="takeWayOut" />
            <div class="flex flex-wrap items-center gap-3">
              <UiMenu :groups="addGroups" align="start" content-class="w-56" :aria-label="__('Add a way in')">
                <template #trigger><UiButton icon="lucide-plus" :label="__('Add a way in')" data-testid="add-way" /></template>
              </UiMenu>
              <p class="text-sm text-ink-2" :class="note ? '' : 'sr-only'" role="status" data-testid="sign-in-saved">{{ note }}</p>
            </div>
            <p v-if="switchError" role="alert" class="text-sm font-medium text-danger" data-testid="sign-in-error">{{ switchError }}</p>
          </section>

          <section class="grid gap-3" aria-labelledby="new-accounts-h">
            <h2 id="new-accounts-h" class="text-md font-semibold text-ink">{{ __('New accounts') }}</h2>
            <UiSwitch
              v-if="records.canChangeSignup"
              :model-value="!!records.signup"
              :disabled="signupBusy"
              :label="__('Allow people to create an account')"
              :help="
                __(
                  'Off: people join by invite. On: anyone can create an account on the sign-in page; it cannot open Scheduler until a Scheduler admin gives access. A provider can follow this switch or set its own.',
                )
              "
              data-testid="sw-signup"
              @update:model-value="flipSignup"
            />
            <p v-else class="text-sm text-ink-2" data-testid="signup-who">
              {{ __('Only someone with the Website Manager role can change who may create an account.') }}
            </p>
            <p v-if="signupError" role="alert" class="text-sm font-medium text-danger">{{ signupError }}</p>
          </section>
        </div>
      </UiDataState>
    </template>

    <ProviderDialog v-model:open="dialogOpen" :kind="dialogKind" :editing="dialogKey" @saved="afterDialog(__('Saved'))" @removed="afterDialog(__('Removed'))" />

    <UiAlertDialog
      v-model:open="confirmOpen"
      :title="__('Turn off password sign-in?')"
      :description="confirmText"
      :confirm-label="__('Turn off')"
      :cancel-label="__('Keep it on')"
      :loading="busy === 'password'"
      confirm-testid="password-off-confirm"
      data-testid="password-off-dialog"
      @cancel="keepPassword"
      @confirm="confirmPasswordOff"
    >
      <UiButton :icon="copied ? 'lucide-check' : 'lucide-copy'" :label="copied ? __('Copied') : __('Copy sign-in address')" data-testid="password-off-copy" @click="copyAddress" />
    </UiAlertDialog>
  </div>
</template>
