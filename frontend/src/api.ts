// Thin client for benchpress_scheduler.api.* and the one resourceFetcher for frappe-ui's data layer.
//
//   import { api, ApiError } from '@/api'
//   const rows = await api.get<Booking[]>('host.list_bookings', { tab: 'upcoming' })
//   await api.post('host.cancel_booking', { name, reason })
//
// Why not frappe-ui's own request: its error drops the response body, so a screen cannot read
// `sched_error: {code, data}` (SLOT_TAKEN carries the fresh slots, INVALID carries the fields). ApiError keeps
// {status, code, data, messages}. main.ts installs `schedFetcher` once with setConfig('resourceFetcher', ...), so
// createResource / useList / call-style resources all fail with an ApiError.
// Reads use GET, writes POST (JSON body). X-Frappe-CSRF-Token is sent only when window.csrf_token exists (a Guest
// has none). Nothing here sets allow_guest or skips CSRF; the server decides what a Guest may call.

const PREFIX = '/api/method/benchpress_scheduler.api.'

export class ApiError extends Error {
  status: number
  code: string | null
  data: Record<string, any>
  messages: string[]
  exc_type: string | undefined
  /** Same as `code`, so errorCode() style helpers keep working. */
  title: string | undefined

  constructor(status: number, body: any) {
    const messages = serverMessages(body)
    super(messages[0] || `Request failed (${status})`)
    this.name = 'ApiError'
    this.status = status
    this.code = body?.sched_error?.code || null
    this.data = body?.sched_error?.data || {}
    this.title = this.code || undefined
    this.messages = messages
    this.exc_type = body?.exc_type
  }
}

function serverMessages(body: any): string[] {
  const out: string[] = []
  try {
    for (const raw of JSON.parse(body?._server_messages || '[]')) {
      try {
        const m = JSON.parse(raw)
        if (m?.message) out.push(String(m.message))
      } catch {
        if (raw) out.push(String(raw))
      }
    }
  } catch {
    // no server messages
  }
  if (!out.length && body?._error_message) out.push(String(body._error_message))
  if (!out.length && typeof body?.message === 'string' && body.message) out.push(body.message)
  return out
}

function queryString(args: Record<string, any>): string {
  const qs = new URLSearchParams()
  for (const [k, v] of Object.entries(args)) {
    if (v === undefined || v === null) continue
    qs.set(k, typeof v === 'object' ? JSON.stringify(v) : String(v))
  }
  return qs.toString()
}

interface SendOptions {
  method: 'GET' | 'POST'
  url: string
  args?: Record<string, any>
  signal?: AbortSignal
}

async function send<T>({ method, url, args = {}, signal }: SendOptions): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  let body: string | undefined
  if (method === 'GET') {
    const s = queryString(args)
    if (s) url += (url.includes('?') ? '&' : '?') + s
  } else {
    headers['Content-Type'] = 'application/json; charset=utf-8'
    body = JSON.stringify(args)
  }
  if (window.csrf_token) headers['X-Frappe-CSRF-Token'] = window.csrf_token
  const res = await window.fetch(url, { method, headers, body, signal, credentials: 'same-origin', cache: 'no-store' })
  let data: any = null
  try {
    data = await res.json()
  } catch {
    data = null
  }
  if (!res.ok) throw new ApiError(res.status, data)
  if (url.startsWith('/api/v2/')) return data?.data as T
  return (data?.docs ? data : data?.message) as T
}

export const api = {
  get: <T = any>(name: string, args?: Record<string, any>) => send<T>({ method: 'GET', url: PREFIX + name, args }),
  post: <T = any>(name: string, args?: Record<string, any>) => send<T>({ method: 'POST', url: PREFIX + name, args }),
}

/** A copy of a document that is not saved yet (REST v2 `/copy`): child rows lose their names, the parent keeps every
 * field (no_copy ones too), so the caller drops what must not be copied before it inserts. */
export function getDocumentCopy<T = Record<string, any>>(doctype: string, name: string): Promise<T> {
  const url = `/api/v2/document/${encodeURIComponent(doctype)}/${encodeURIComponent(name)}/copy`
  return send<T>({ method: 'GET', url })
}

/**
 * The resourceFetcher frappe-ui's createResource calls with its options ({url, method, params, signal, ...}).
 * `url` may be a short name ('host.list_bookings'), a dotted path of ours, a full dotted method, or an absolute path.
 */
export function schedFetcher(options: { url?: string; method?: string; params?: Record<string, any>; signal?: AbortSignal }): Promise<any> {
  let url = options.url || ''
  if (!url) throw new Error('[schedFetcher] url is required')
  if (!url.startsWith('/')) url = url.startsWith('benchpress_scheduler.') || url.startsWith('frappe.') ? '/api/method/' + url : PREFIX + url
  const method = (options.method || 'POST').toUpperCase() === 'GET' ? 'GET' : 'POST'
  return send({ method, url, args: options.params || {}, signal: options.signal })
}
