<script setup lang="ts">
// Branding, admin only (44-ux-spec.md section 6.12, S-14, T-45). One record drives this app, every booking page and
// every email. The form sits at the start; the live preview of the booking page sits at the inline end from 1280 px
// (sticky), and above the form as a collapsible "Show preview" below that. The router sends a host to /forbidden.
//
// The preview uses the same code path as the real app: brandVars(primary, mode) from design/brand.js (the function
// brandCss() writes for :root and .dark), so a colour that would fail contrast is corrected here exactly as it is in
// the app. The preview's ground and ink are the tokens of the chosen mode, read from the page's own stylesheets
// (tokens.css :root or .dark), so a light preview stays light while the app itself is dark.
//
// Saving: the Save button at the end of the form (UiForm submit). The result shows beside it in a role=status line
// ("Branding saved", then "Unsaved changes" after the next edit); a refusal shows by its field or as "Not saved. {0}"
// beside Save. No toast (section 10, row 16). Saved through frappe.client: the Scheduler Branding controller names
// every wrong field (sched_error data.fields).
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { createDocumentResource } from 'frappe-ui'
import PageHeader from '@/components/common/PageHeader.vue'
import StateMessage from '@/components/common/StateMessage.vue'
import BrandForm, { isHex, modeTokens, type BrandData } from '@/components/host/BrandForm.vue'
import { UiButton, UiCollapsible, UiDataState, UiForm, UiToggleGroup, failureState } from '@/components/ui'
import { __ } from '@/i18n'
import { ApiError } from '@/api'
import { brandVars, DEFAULT_BRANDING, initialsOf, logoOf, markOf } from '@/design/brand.js'
import { errorMessage } from '@/lib/errors'
import { updateBranding } from '@/stores/branding'

const BRANDING = 'Scheduler Branding'
const brandingDoc = createDocumentResource<Record<string, any>>({ doctype: BRANDING, name: BRANDING, auto: false })

const DEFAULTS: BrandData = {
  organisation_name: '',
  short_name: '',
  logo: '',
  logo_dark: '',
  favicon: '',
  primary_color: DEFAULT_BRANDING.primary_color,
  accent_color: '',
  email_footer_text: '',
}
/** The fields this page edits and sends. accent_color is kept as loaded and never sent (BrandForm header). */
const EDITED = ['organisation_name', 'short_name', 'logo', 'logo_dark', 'favicon', 'primary_color', 'email_footer_text'] as const

const loading = ref(true)
const loadError = ref<unknown>(null)
const form = ref<BrandData>({ ...DEFAULTS })
// What the server last gave us: an unchanged image (for example the built-in demo logo) is not sent back, because
// the server only accepts files uploaded through the uploader.
const loaded = ref<BrandData>({ ...DEFAULTS })
const saving = ref(false)
const status = ref<'idle' | 'saved' | 'error'>('idle')
const saveError = ref<unknown>(null)
const mode = ref<'light' | 'dark'>('light')

/** The Scheduler Branding record (older sample keys tolerated). */
function normalise(r: Record<string, any> | null | undefined): BrandData {
  const s = (v: unknown) => (typeof v === 'string' ? v : '')
  const x = r || {}
  return {
    organisation_name: s(x.organisation_name) || s(x.brand_name),
    short_name: s(x.short_name),
    logo: s(x.logo),
    logo_dark: s(x.logo_dark),
    favicon: s(x.favicon),
    primary_color: (s(x.primary_color) || DEFAULTS.primary_color).toUpperCase(),
    accent_color: s(x.accent_color).toUpperCase(),
    email_footer_text: s(x.email_footer_text) || s(x.footer_text),
  }
}

async function load() {
  loading.value = true
  loadError.value = null
  try {
    await brandingDoc.reload()
    form.value = normalise(brandingDoc.doc)
    loaded.value = { ...form.value }
    status.value = 'idle'
  } catch (e) {
    loadError.value = e
  } finally {
    loading.value = false
  }
}
onMounted(load)

const dirty = computed(() => EDITED.some((k) => String(form.value[k] ?? '').trim() !== String(loaded.value[k] ?? '').trim()))
// The line beside Save ("Branding saved" or "Not saved") stays until the next edit, then reads "Unsaved changes".
watch(form, () => {
  if (status.value !== 'idle' && dirty.value) status.value = 'idle'
})

// Field errors the server named (ApiError data.fields): UiForm shows them by the field with the same name and
// clears each when it is edited. The image slots are not form fields, so BrandForm shows theirs under the button.
const SLOTS = ['logo', 'logo_dark', 'favicon'] as const
const slotErrors = computed<Partial<Record<keyof BrandData, string>>>(() => {
  const f = saveError.value instanceof ApiError ? (saveError.value as ApiError).data?.fields : null
  if (!f || typeof f !== 'object' || Array.isArray(f)) return {}
  return Object.fromEntries(Object.entries(f as Record<string, unknown>).filter(([k]) => (SLOTS as readonly string[]).includes(k)).map(([k, v]) => [k, String(v)]))
})
const hasFieldErrors = computed(() => {
  const f = saveError.value instanceof ApiError ? (saveError.value as ApiError).data?.fields : null
  return Array.isArray(f) ? f.length > 0 : !!f && typeof f === 'object' && Object.keys(f).length > 0
})

async function save() {
  saving.value = true
  saveError.value = null
  try {
    const payload = { ...form.value, organisation_name: form.value.organisation_name.trim(), short_name: form.value.short_name.trim() }
    const send: Record<string, unknown> = {}
    for (const k of EDITED) send[k] = payload[k]
    for (const k of SLOTS) if (payload[k] === loaded.value[k]) delete send[k]
    await brandingDoc.setValue.submit(send)
    const next = normalise(brandingDoc.doc || payload)
    form.value = next
    loaded.value = { ...next }
    updateBranding(next)
    status.value = 'saved'
  } catch (e) {
    saveError.value = e
    status.value = 'error'
  } finally {
    saving.value = false
  }
}

// ------------------------------------------------------------------ layout: two columns from 1280 px
const WIDE = '(min-width: 1280px)'
const mq = typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(WIDE) : null
const wide = ref(!!mq?.matches)
const onWide = () => (wide.value = !!mq?.matches)
onMounted(() => mq?.addEventListener?.('change', onWide))
onUnmounted(() => mq?.removeEventListener?.('change', onWide))
const previewOpen = ref(true)
// Reading and Tab order follow what is seen: the form first beside the preview, the preview first above the form.
const parts = computed(() => (wide.value ? (['form', 'preview'] as const) : (['preview', 'form'] as const)))

// ------------------------------------------------------------------ preview
const modeOptions = computed(() => [
  { value: 'light', label: __('Light'), testid: 'preview-light' },
  { value: 'dark', label: __('Dark'), testid: 'preview-dark' },
])

// modeTokens (BrandForm.vue): the custom properties of one mode as tokens.css defines them, without the accent group.

// The last valid colour typed, so the preview does not jump while a hex is half typed.
const lastGood = ref(DEFAULTS.primary_color)
watch(
  () => form.value.primary_color,
  (v) => {
    if (isHex(v)) lastGood.value = v.toUpperCase()
  },
  { immediate: true },
)
const previewStyle = computed(() => ({
  ...modeTokens(mode.value),
  ...brandVars(lastGood.value, mode.value),
  colorScheme: mode.value,
  color: 'var(--color-ink)',
}))
const previewName = computed(() => form.value.organisation_name.trim() || DEFAULT_BRANDING.organisation_name)
const previewLogo = computed(() => logoOf(form.value, mode.value === 'dark'))
const previewMark = computed(() => markOf(form.value))

// A sample fortnight of the booking calendar: Monday first, two closed weekends, the 9th picked. Day and time words
// come from Intl in the viewer's language.
const locale = typeof navigator !== 'undefined' ? navigator.language : undefined
const weekdays = computed(() => {
  const f = new Intl.DateTimeFormat(locale, { weekday: 'narrow' })
  return Array.from({ length: 7 }, (_, i) => ({ key: i, text: f.format(new Date(2024, 0, 1 + i)) }))
})
const days = Array.from({ length: 14 }, (_, i) => ({ n: i + 1, open: i % 7 < 5, picked: i + 1 === 9 }))
const times = computed(() => {
  const f = new Intl.DateTimeFormat(locale, { hour: 'numeric', minute: '2-digit' })
  return [
    { key: 'a', text: f.format(new Date(2024, 0, 9, 9, 0)), picked: false },
    { key: 'b', text: f.format(new Date(2024, 0, 9, 9, 30)), picked: true },
  ]
})
</script>

<template>
  <div data-testid="page-branding">
    <PageHeader :title="__('Branding')" :subtitle="__('You set this up for the whole workspace. Booking pages, emails and this app show it.')" />

    <StateMessage v-if="loading" state="loading" :rows="6" data-testid="branding-loading" />
    <!-- UX-R: a failed load is forbidden (403), offline (no answer) or a server error, in UiDataState's words (44 section 6.0). -->
    <UiDataState v-else-if="loadError" :state="failureState(loadError)" :label="__('Branding')" data-testid="branding-error" @retry="load" />
    <div v-else class="grid items-start gap-8 xl:grid-cols-[minmax(0,35rem)_minmax(0,25rem)] xl:gap-12">
      <template v-for="part in parts" :key="part">
        <section
          v-if="part === 'preview'"
          class="flex flex-col gap-3 xl:sticky xl:top-6"
          :aria-label="__('Preview')"
          data-testid="brand-preview-panel"
        >
          <h2 v-if="wide" class="text-md font-semibold text-ink">{{ __('Preview') }}</h2>
          <component
            :is="wide ? 'div' : UiCollapsible"
            v-bind="wide ? { class: 'flex flex-col gap-3' } : { open: previewOpen, label: previewOpen ? __('Hide preview') : __('Show preview'), variant: 'quiet', 'data-testid': 'preview-toggle', 'onUpdate:open': (v: boolean) => (previewOpen = v) }"
          >
            <div class="flex flex-col gap-3" :class="wide ? '' : 'pt-3'">
              <UiToggleGroup v-model="mode" :options="modeOptions" :label="__('Preview mode')" size="sm" class="self-start" data-testid="preview-mode" />

              <!-- The booking page as an invitee sees it. Nothing in it is a control. -->
              <div
                :class="mode === 'dark' ? 'dark' : ''"
                class="overflow-hidden rounded-surface border border-line bg-paper"
                :style="previewStyle"
                :data-mode="mode"
                data-testid="brand-preview"
              >
                <div class="flex h-14 items-center gap-3 border-b border-line px-4" data-testid="preview-header">
                  <img v-if="previewLogo" :src="previewLogo" alt="" class="h-auto max-h-8 w-auto max-w-40 object-contain" data-testid="preview-logo" />
                  <template v-else>
                    <img v-if="previewMark" :src="previewMark" alt="" class="size-6 shrink-0 rounded-control object-contain" />
                    <span class="min-w-0 truncate text-md font-semibold" data-testid="preview-name">{{ previewName }}</span>
                  </template>
                </div>

                <div class="flex flex-col gap-4 p-4" data-testid="preview-card">
                  <div class="flex items-center gap-3">
                    <span
                      class="flex size-9 shrink-0 items-center justify-center rounded-full bg-accent-soft text-xs font-semibold text-accent-strong"
                      aria-hidden="true"
                      data-part="avatar"
                      >{{ initialsOf(previewName) }}</span
                    >
                    <div class="min-w-0">
                      <p class="truncate text-sm text-ink-2">{{ previewName }}</p>
                      <p class="truncate text-md font-semibold">{{ __('Intro call') }}</p>
                    </div>
                    <span class="ms-auto shrink-0 text-sm tabular-nums text-ink-2">{{ __('30 min') }}</span>
                  </div>

                  <div class="grid grid-cols-7 gap-1 text-center text-sm tabular-nums" aria-hidden="true">
                    <span v-for="w in weekdays" :key="'w' + w.key" class="pb-1 text-xs font-medium text-ink-2">{{ w.text }}</span>
                    <span
                      v-for="d in days"
                      :key="d.n"
                      class="flex aspect-square items-center justify-center rounded-control border"
                      :class="
                        d.picked
                          ? 'border-accent bg-accent font-semibold text-accent-ink'
                          : d.open
                            ? 'border-line bg-paper-2 font-semibold'
                            : 'border-transparent text-ink-2'
                      "
                      :data-part="d.picked ? 'picked-day' : undefined"
                      >{{ d.n }}</span
                    >
                  </div>

                  <div class="grid grid-cols-2 gap-2" aria-hidden="true">
                    <span
                      v-for="t in times"
                      :key="t.key"
                      class="flex min-h-9 items-center justify-center rounded-control border text-sm tabular-nums"
                      :class="t.picked ? 'border-accent bg-accent font-semibold text-accent-ink' : 'border-edge bg-paper-2'"
                      >{{ t.text }}</span
                    >
                  </div>

                  <span
                    class="flex min-h-9 items-center justify-center rounded-control bg-accent text-sm font-semibold text-accent-ink"
                    data-part="confirm"
                    >{{ __('Confirm') }}</span
                  >
                </div>
              </div>

              <p class="text-sm text-ink-2">{{ __('The preview updates as you type. Save to apply it to the app, every booking page and every email.') }}</p>
            </div>
          </component>
        </section>

        <UiForm v-else :summary="false" :server-error="saveError" class="min-w-0" data-testid="branding-form" @submit="save">
          <BrandForm v-model="form" :errors="slotErrors" :saved="loaded" />

          <div class="mt-10 flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line pt-6">
            <UiButton type="submit" variant="primary" :label="__('Save')" :loading="saving" data-testid="save-branding" />
            <p role="status" aria-live="polite" class="min-w-0 text-sm" data-testid="branding-status">
              <span v-if="saving" class="sr-only">{{ __('Saving') }}</span>
              <span v-else-if="status === 'saved'" class="inline-flex items-center gap-1.5 text-ink-2" data-testid="branding-saved"
                ><span class="lucide-check size-4 shrink-0 text-ok" aria-hidden="true"></span>{{ __('Branding saved') }}</span
              >
              <span v-else-if="status === 'error'" class="inline-flex items-start gap-1.5 font-medium text-danger" data-testid="branding-not-saved"
                ><span class="lucide-circle-alert mt-0.5 size-4 shrink-0" aria-hidden="true"></span
                >{{ hasFieldErrors ? __('Not saved. Fix the fields marked above.') : __('Not saved. {0}', [errorMessage(saveError)]) }}</span
              >
              <span v-else-if="dirty" class="text-ink-2" data-testid="unsaved">{{ __('Unsaved changes') }}</span>
            </p>
          </div>
        </UiForm>
      </template>
    </div>
  </div>
</template>
