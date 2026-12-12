// Untrusted-side client: fetches the sealed query from the API and subscribes with Neon's Realtime SDK.
import "./env.mjs"
import { createRealtimeClient } from "@neon/realtime/client"

const api = process.env.REALTIME_API || "http://127.0.0.1:8787"
const fetchSealed = async () => {
  const r = await fetch(`${api}/realtime/announcements/live`, { method: "POST" })
  if (!r.ok) throw new Error(`seal endpoint ${r.status}`)
  return r.json()
}

export async function subscribe(onEvent = console.log) {
  const client = createRealtimeClient({ url: process.env.NEON_REALTIME_URL, logLevel: "warn" })
  const subscription = client.subscribe(await fetchSealed())
  subscription.onStateChange((s) => onEvent({ kind: "state", status: s.status, error: s.error?.message }))
  subscription.onUpdate((u) => {
    if (u.type === "rows") onEvent({ kind: "initial", count: u.rows.length, rows: u.rows.map((r) => r.row) })
    else onEvent({ kind: "changes", changes: u.changes.filter((c) => c.type !== "move").map((c) => ({ op: c.type, row: c.row, rowId: c.rowId })) })
  })
  return { client, subscription, renew: async () => subscription.renew(await fetchSealed()) }
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const { client } = await subscribe((e) => console.log(new Date().toISOString(), JSON.stringify(e)))
  process.once("SIGINT", () => { client.close(); process.exit(0) })
}
