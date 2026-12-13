<script setup lang="ts">
// User menu (44-ux-spec.md section 2.1; UiMenu = Reka DropdownMenu, APG menu button). Trigger: the avatar and, from
// 640 px, the full name (48-ceo-review M15: a first name alone, "Demo", told two people apart by nothing). Content header: full name, the role in words (role-chip), "Demo data" on demo sites.
// Items: Settings (opens the Settings dialog over the screen: profile, and for admins the workspace, branding, people
// and integrations; owner, 11 Dec 2026: Settings sits here, not in the sidebar);
// Theme as radio items (Light, Dark, System); Apps (two or more apps; never Desk: owner, 12 Dec 2026, every setting
// is in the app); "Install app" while the browser offers it; Log out (POST logout, then /login).
import { computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { settingsTo } from '@/lib/settingsLink'
import { __ } from '@/i18n'
import { UiButton, UiMenu } from '@/components/ui'
import type { UiMenuGroup } from '@/components/ui'
import { initials, logout, roleName, session } from '@/stores/session'
import { setTheme, theme } from '@/stores/branding'
import { apps, loadApps } from '@/stores/apps'
import { promptInstall, pwa } from '@/stores/pwa'

const router = useRouter()
const userInitials = computed(() => initials(session.fullName))
const name = computed(() => (session.fullName || '').trim() || session.user)

onMounted(loadApps)

const appGroup = computed<UiMenuGroup[]>(() => {
  const items: UiMenuGroup['items'] = apps.list.map((a) => ({
    key: 'app-' + a.name,
    testid: 'app-' + a.name,
    label: a.title,
    image: a.logo,
    icon: 'lucide-layout-grid',
    hint: a.name === 'benchpress_scheduler' ? __('(this app)') : undefined,
    onSelect: () => window.location.assign(a.route),
  }))
  if (items.length < 2) return []
  return [{ label: __('Apps'), items }]
})
// The same icon the installed app gets (public/manifest.json), so the row shows what will land on the desktop.
const INSTALL_ICON = '/assets/benchpress_scheduler/images/benchpress-scheduler-192.png'
const installGroup = computed<UiMenuGroup[]>(() =>
  pwa.canInstall && !pwa.standalone
    ? [{ items: [{ key: 'install', testid: 'install-app', label: __('Install app'), image: INSTALL_ICON, icon: 'lucide-download', onSelect: () => promptInstall() }] }]
    : [],
)

const groups = computed<UiMenuGroup[]>(() => [
  { items: [{ key: 'settings', testid: 'menu-settings', label: __('Settings'), icon: 'lucide-settings', onSelect: () => router.push(settingsTo('profile')) }] },
  {
    label: __('Theme'),
    radio: true,
    items: [
      { key: 'light', label: __('Light'), icon: 'lucide-sun', checked: theme.mode === 'light', onSelect: () => setTheme('light') },
      { key: 'dark', label: __('Dark'), icon: 'lucide-moon', checked: theme.mode === 'dark', onSelect: () => setTheme('dark') },
      { key: 'system', label: __('System'), icon: 'lucide-monitor', checked: theme.mode === 'system', onSelect: () => setTheme('system') },
    ],
  },
  ...appGroup.value,
  ...installGroup.value,
  { items: [{ key: 'logout', label: __('Log out'), icon: 'lucide-log-out', onSelect: () => logout() }] },
])
</script>

<template>
  <UiMenu :groups="groups" align="end" content-class="w-64" :aria-label="__('User menu')">
    <template #trigger>
      <UiButton
        variant="quiet"
        :aria-label="__('User menu, {0}', [name])"
        data-testid="user-menu"
      >
        <span class="flex size-8 shrink-0 items-center justify-center overflow-hidden rounded-full bg-sunk text-xs font-semibold text-ink" aria-hidden="true">
          <img v-if="session.image" :src="session.image" alt="" class="size-full object-cover" />
          <template v-else>{{ userInitials }}</template>
        </span>
        <span class="hidden max-w-48 truncate text-sm font-medium text-ink sm:block">{{ name }}</span>
        <span class="lucide-chevron-down hidden size-4 shrink-0 text-ink-2 sm:block" aria-hidden="true"></span>
      </UiButton>
    </template>
    <template #header>
      <div class="px-4 pb-2 pt-1">
        <p class="truncate text-sm font-semibold text-ink">{{ session.fullName }}</p>
        <p class="text-xs text-ink-2" data-testid="role-chip">{{ roleName() }}</p>
        <p v-if="session.demoMode" class="mt-1 flex items-center gap-1.5 text-xs text-ink-2">
          <span class="lucide-flask-conical size-3.5 shrink-0 text-warn" aria-hidden="true"></span>{{ __('Demo data') }}
        </p>
      </div>
    </template>
  </UiMenu>
</template>
