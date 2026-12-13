// Leaving a changed page in the Settings pane asks "Discard your changes?" first (design.md §2.3), as the assignment
// rule page does: Cancel and Back, another Settings section, closing Settings (all change the address) and closing
// the tab (beforeunload). `param` is the query value that opens the page (`way`, `app`); leaving drops it.
import { onBeforeUnmount, ref, type Ref } from 'vue'
import { useRoute, useRouter, type LocationQueryRaw, type RouteLocationRaw } from 'vue-router'

export function useLeaveGuard(param: string, dirty: Ref<boolean>) {
  const route = useRoute()
  const router = useRouter()
  const discardOpen = ref(false)
  let leaving = false
  let pending: RouteLocationRaw | null = null

  function listQuery(): LocationQueryRaw {
    const query: LocationQueryRaw = { ...route.query }
    delete query[param]
    delete query.type
    return query
  }
  function listLocation(): RouteLocationRaw {
    return { path: route.path, query: listQuery() }
  }
  /** Back through history when the list is the entry before, else in place. */
  function navigate(to: RouteLocationRaw) {
    leaving = true
    const target = router.resolve(to).fullPath
    const back = (window.history.state as { back?: string } | null)?.back
    if (back && back === target) router.back()
    else router.replace(to)
  }
  /** To the list without asking (after a save or a delete). */
  function leave(query: Record<string, string> = {}) {
    navigate({ path: route.path, query: { ...listQuery(), ...query } })
  }
  function requestLeave() {
    if (dirty.value) {
      pending = listLocation()
      discardOpen.value = true
    } else navigate(listLocation())
  }
  function discard() {
    const to = pending || listLocation()
    pending = null
    discardOpen.value = false
    navigate(to)
  }
  function keepEditing() {
    pending = null
  }

  const removeGuard = router.beforeEach((to, from) => {
    if (leaving || !dirty.value) return true
    const leaves = to.path !== from.path || to.query.settings !== from.query.settings || to.query[param] !== from.query[param]
    if (!leaves) return true
    pending = to.fullPath
    discardOpen.value = true
    return false
  })
  function onBeforeUnload(event: BeforeUnloadEvent) {
    if (!dirty.value || leaving) return
    event.preventDefault()
    event.returnValue = ''
  }
  window.addEventListener('beforeunload', onBeforeUnload)
  onBeforeUnmount(() => {
    removeGuard()
    window.removeEventListener('beforeunload', onBeforeUnload)
  })

  return { discardOpen, requestLeave, discard, keepEditing, leave }
}
