// End-to-end proof: start the API, subscribe, insert a real row, wait for the subscriber to receive it.
import "./env.mjs"
import { server, close } from "./server.mjs"
import { subscribe } from "./subscriber.mjs"

const log = (...a) => console.log(new Date().toISOString().slice(11, 23), ...a)
await new Promise((ok) => server.listen(8787, ok)); log("api up on :8787")
const title = process.argv[2] || `HACKFEST live test ${new Date().toISOString()}`
let resolveSeen; const seen = new Promise((ok) => (resolveSeen = ok))
let live; const isLive = new Promise((ok) => (live = ok))

const { client, subscription } = await subscribe((e) => {
  if (e.kind === "state") { log("state:", e.status, e.error || ""); if (e.status === "live") live() }
  if (e.kind === "initial") log(`initial result: ${e.count} row(s)`)
  if (e.kind === "changes") for (const c of e.changes) { log(`subscriber got ${c.op}:`, JSON.stringify(c.row)); if (c.row?.title === title) resolveSeen(c.row) }
})
await Promise.race([isLive, new Promise((_, no) => setTimeout(() => no(new Error("never went live")), 30000))])

const r = await fetch("http://127.0.0.1:8787/realtime/announcements", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ title }) })
const write = await r.json(); log(`inserted row id=${write.id} (txid ${write.txid})`)
await subscription.awaitTxId(write.txid, 15000).then(() => log("awaitTxId: write is visible in the live query")).catch((e) => log("awaitTxId:", e.message))
const row = await Promise.race([seen, new Promise((_, no) => setTimeout(() => no(new Error("no change received in 15s")), 15000))])
log("PASS: subscriber received the new row", JSON.stringify(row))
subscription.unsubscribe(); client.close(); await close(); process.exit(0)
