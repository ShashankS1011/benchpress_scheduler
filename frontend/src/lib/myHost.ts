// The signed-in person's Scheduler Host name, for the documents a host creates through frappe.client (a schedule, an
// event type of their own). The permission hooks refuse a host's document that names another host.
import { createResource } from 'frappe-ui'
import { session } from '@/stores/session'

const hostName = createResource<{ name?: string } | null>({ url: 'frappe.client.get_value', method: 'GET' })
let pending: Promise<string | null> | null = null

export function getMyHost(): Promise<string | null> {
  if (!session.host) return Promise.resolve(null)
  if (session.host.name) return Promise.resolve(session.host.name)
  pending ||= hostName
    .fetch({ doctype: 'Scheduler Host', filters: { user: session.user }, fieldname: 'name' })
    .then((value: { name?: string } | null) => value?.name || null)
    .catch((error: unknown) => {
      pending = null
      throw error
    })
  return pending
}
