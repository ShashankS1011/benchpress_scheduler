// What the workspace still needs before hosts can do everything (plan 40 §3.1, host.get_setup_state). Loaded once per
// dashboard load and shared by the dashboard, its checklist and warnings, and the Integrations cards:
//
//   import { setup, loadSetup } from '@/stores/setup'
//   onMounted(() => loadSetup({ fresh: true }))   // the Dashboard: one request per visit
//   onMounted(() => loadSetup())                  // anyone else: reuses the answer, or the request already running
//   setup.waitingOn   // [{key: 'email' | 'calendar_keys' | 'mail_failed', by: 'system_manager' | 'scheduler_admin'}]
//   setup.workspace   // null for a host; {ready, steps: [...5]} for a Scheduler admin
//
// The store holds waitingOn and workspace only. No admin is ever named to a host (plan 40 §1 D-30, owner 11 Dec 2026):
// the server sends no `admins` key, and if one ever arrives it is dropped here, field by field, with any other key the
// contract does not list. The words a host reads are "Waiting for a Scheduler admin in your workspace to ...", for
// every key, whoever `by` is. There is no helper that returns a person's name, and none may be added.
import { reactive } from 'vue'
import { api } from '@/api'

export type WaitingKey = 'email' | 'calendar_keys' | 'mail_failed'
export type SetupBy = 'system_manager' | 'scheduler_admin'
export type StepKey = 'email' | 'integrations' | 'branding' | 'people' | 'teams'

export interface WaitingOn {
  key: WaitingKey
  /** Who does it: a System Manager (email account, Google keys) or a Scheduler Admin. Never a person. */
  by: SetupBy
}

export interface SetupStep {
  key: StepKey
  done: boolean
  required: boolean
  by: SetupBy
  /** The signed-in admin can do this step themselves (System Manager for email and integrations). */
  can_do: boolean
  /** Counts and flags for the step's line, e.g. {hosts: 4, invited: 0}; `account` (the Email Account name) for email. */
  detail: Record<string, string | number | boolean>
}

export interface WorkspaceState {
  ready: boolean
  /** In the server's order: email, integrations, branding, people, teams. */
  steps: SetupStep[]
}

interface SetupState {
  waitingOn: WaitingOn[]
  workspace: WorkspaceState | null
  /** A request is running. */
  loading: boolean
  /** At least one answer has arrived. */
  loaded: boolean
  /** The last request failed (an ApiError or a network error); the last good answer is kept. */
  error: unknown
}

export const WAITING_KEYS: readonly WaitingKey[] = ['email', 'calendar_keys', 'mail_failed']
export const STEP_KEYS: readonly StepKey[] = ['email', 'integrations', 'branding', 'people', 'teams']
const BY: readonly SetupBy[] = ['system_manager', 'scheduler_admin']

export const setup = reactive<SetupState>({ waitingOn: [], workspace: null, loading: false, loaded: false, error: null })

const isObj = (v: unknown): v is Record<string, any> => !!v && typeof v === 'object' && !Array.isArray(v)
const by = (v: unknown): SetupBy => (BY.includes(v as SetupBy) ? (v as SetupBy) : 'scheduler_admin')
const flag = (v: unknown) => v === true || v === 1 || v === '1'

function detailOf(v: unknown): SetupStep['detail'] {
  const out: SetupStep['detail'] = {}
  if (!isObj(v)) return out
  for (const [k, x] of Object.entries(v)) {
    if (typeof x === 'string' || typeof x === 'number' || typeof x === 'boolean') out[k] = x
  }
  return out
}

/** Keep the two contract keys, each field named explicitly. Anything else in the answer (an `admins` list included)
 * never reaches the store. Unknown waiting or step keys are dropped too: the UI has no words for them. */
export function normaliseSetup(raw: unknown): { waitingOn: WaitingOn[]; workspace: WorkspaceState | null } {
  const r = isObj(raw) ? raw : {}
  const waitingOn: WaitingOn[] = (Array.isArray(r.waiting_on) ? r.waiting_on : [])
    .filter((w: unknown) => isObj(w) && WAITING_KEYS.includes(w.key))
    .map((w: Record<string, any>) => ({ key: w.key as WaitingKey, by: by(w.by) }))
  let workspace: WorkspaceState | null = null
  if (isObj(r.workspace)) {
    const steps: SetupStep[] = (Array.isArray(r.workspace.steps) ? r.workspace.steps : [])
      .filter((s: unknown) => isObj(s) && STEP_KEYS.includes(s.key))
      .map((s: Record<string, any>) => ({
        key: s.key as StepKey,
        done: flag(s.done),
        required: flag(s.required),
        by: by(s.by),
        can_do: flag(s.can_do),
        detail: detailOf(s.detail),
      }))
    workspace = { ready: flag(r.workspace.ready), steps }
  }
  return { waitingOn, workspace }
}

let inFlight: Promise<void> | null = null
// Bumped by resetSetup(), so an answer that arrives after a reset is not written into the fresh state.
let generation = 0

/**
 * Fetch host.get_setup_state. A call while a request is running shares it. Without `fresh`, an answer already loaded
 * is reused; the Dashboard passes `fresh: true` on mount so each dashboard visit asks once.
 */
export function loadSetup(opts: { fresh?: boolean } = {}): Promise<void> {
  if (inFlight) return inFlight
  if (setup.loaded && !opts.fresh) return Promise.resolve()
  setup.loading = true
  const mine = generation
  inFlight = api
    .get<unknown>('host.get_setup_state')
    .then((answer) => {
      if (mine !== generation) return
      const n = normaliseSetup(answer)
      setup.waitingOn = n.waitingOn
      setup.workspace = n.workspace
      setup.loaded = true
      setup.error = null
    })
    .catch((e: unknown) => {
      if (mine === generation) setup.error = e
    })
    .finally(() => {
      if (mine !== generation) return
      setup.loading = false
      inFlight = null
    })
  return inFlight
}

/** True while the workspace waits on this step for the signed-in user. */
export const isWaitingOn = (key: WaitingKey): boolean => setup.waitingOn.some((w) => w.key === key)

/** Back to the empty state (tests, sign-out). */
export function resetSetup(): void {
  setup.waitingOn = []
  setup.workspace = null
  setup.loading = false
  setup.loaded = false
  setup.error = null
  inFlight = null
  generation++
}
