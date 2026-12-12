// The live query, defined once on the server. Read-only, deterministic, keyed by id.
import { rawSql } from "@neon/realtime/server"
export const latestAnnouncements = () =>
  rawSql(`SELECT id, title, created_at FROM public.announcements ORDER BY id DESC LIMIT 20`)
