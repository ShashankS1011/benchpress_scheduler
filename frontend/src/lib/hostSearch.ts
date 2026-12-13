// Active hosts found by name as the person types (UiCombobox `search`), so a picker never loads every host: a workspace
// can have a thousand. The list keeps the option already chosen, so its label stays when the results change.
//
//   const hostSearch = useHostSearch()
//   <UiCombobox v-model="host" :options="hostSearch.options()" clearable @search="hostSearch.search" />
import { ref } from 'vue'
import { createResource } from 'frappe-ui'
import type { UiComboOption } from '@/components/ui/UiCombobox.vue'

export const HOST_RESULTS = 20
const SEARCH_DELAY_MS = 250

export interface FoundHost {
  name: string
  display_name: string
  photo?: string
}

export function useHostSearch(options: { exclude?: () => string[] } = {}) {
  const resource = createResource<FoundHost[]>({ url: 'frappe.client.get_list', method: 'GET' })
  const found = ref<FoundHost[]>([])
  const chosen = ref<UiComboOption[]>([])
  const results = ref<UiComboOption[]>([])
  let timer: number | undefined
  let latest = 0

  async function getHosts(query: string): Promise<FoundHost[]> {
    const filters: unknown[] = [['is_active', '=', 1]]
    if (query) filters.push(['display_name', 'like', `%${query}%`])
    const excluded = options.exclude?.() || []
    if (excluded.length) filters.push(['name', 'not in', excluded])
    const rows = await resource.fetch({
      doctype: 'Scheduler Host',
      fields: ['name', 'display_name', 'photo'],
      filters,
      order_by: 'display_name asc',
      limit_page_length: HOST_RESULTS,
    })
    return Array.isArray(rows) ? rows : []
  }

  async function load(query: string, run: number) {
    try {
      const rows = await getHosts(query)
      if (run !== latest) return
      found.value = rows
      results.value = rows.map((row) => ({ label: row.display_name || row.name, value: row.name }))
    } catch {
      if (run === latest) results.value = []
    }
  }

  let asked: string | null = null

  /** The first hosts at once for an empty query; a typed one waits for a pause in typing. The same query twice in a
   * row (the field asks again when it opens) is not sent again. */
  function search(query: string): Promise<void> | void {
    const text = query.trim()
    if (text === asked) return
    asked = text
    window.clearTimeout(timer)
    const run = ++latest
    if (!text) return load(text, run)
    timer = window.setTimeout(() => load(text, run), SEARCH_DELAY_MS)
  }

  /** Ask again for the same query, for when the hosts to leave out changed. */
  function refresh() {
    const text = asked || ''
    asked = null
    return search(text)
  }

  function remember(option: UiComboOption | undefined) {
    if (option && !chosen.value.some((row) => row.value === option.value)) chosen.value = [option]
  }

  return {
    found,
    search,
    refresh,
    remember,
    /** The results, with the chosen option first when it is not among them. */
    options: () => [...chosen.value.filter((row) => !results.value.some((r) => r.value === row.value)), ...results.value],
  }
}
