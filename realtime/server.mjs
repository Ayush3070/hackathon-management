// Tiny trusted backend for the live query (Node 22, no framework).
//   POST /realtime/announcements/live -> sealed query (bearer capability, never logged)
//   POST /realtime/announcements      -> {title} insert, returns { kind, id, txid }
// In production, put an auth check (e.g. the Flask admin session) in front of POST /realtime/announcements.
import "./env.mjs"
import { dbName } from "./env.mjs"
import http from "node:http"
import pg from "pg"
import { createRealtime } from "@neon/realtime/server"
import { latestAnnouncements } from "./queries.mjs"

export const realtime = createRealtime({ secret: process.env.NEON_REALTIME_SECRET, db: dbName })
const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL.replace("sslmode=require", "sslmode=verify-full"), max: 3 })

const json = (res, code, body) => { res.writeHead(code, { "content-type": "application/json" }); res.end(JSON.stringify(body)) }
const readBody = (req) => new Promise((ok, bad) => { let s = ""; req.on("data", (c) => (s += c)); req.on("end", () => { try { ok(s ? JSON.parse(s) : {}) } catch (e) { bad(e) } }) })

export const server = http.createServer(async (req, res) => {
  try {
    if (req.method === "POST" && req.url === "/realtime/announcements/live")
      return json(res, 200, await realtime.seal({ query: latestAnnouncements() }))
    if (req.method === "POST" && req.url === "/realtime/announcements") {
      const { title } = await readBody(req)
      if (typeof title !== "string" || !title.trim() || title.length > 200) return json(res, 400, { error: "title required (max 200 chars)" })
      const { rows } = await pool.query(
        "INSERT INTO public.announcements (title) VALUES ($1) RETURNING id, pg_current_xact_id()::text AS txid", [title.trim()])
      return json(res, 201, { kind: "committed", id: rows[0].id, txid: rows[0].txid })
    }
    json(res, 404, { error: "not found" })
  } catch (e) { console.error("realtime api error:", e.message); json(res, 500, { error: "server error" }) }
})

export const close = async () => { server.close(); await pool.end() }
if (import.meta.url === `file://${process.argv[1]}`) {
  const port = Number(process.env.REALTIME_PORT || process.env.PORT || 8787)
  server.listen(port, "0.0.0.0", () => console.log(`realtime api on http://127.0.0.1:${port}`))
}
