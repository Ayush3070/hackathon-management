// Loads .env then .env.local (later wins) from the project root.
import { config } from "dotenv"
import { fileURLToPath } from "node:url"
import path from "node:path"
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..")
config({ path: path.join(root, ".env"), quiet: true })
config({ path: path.join(root, ".env.local"), override: true, quiet: true })
for (const k of ["DATABASE_URL", "NEON_REALTIME_URL", "NEON_REALTIME_SECRET"])
  if (!process.env[k]) throw new Error(`${k} is missing; run: neon env pull --service postgres --service realtime --file .env.local`)
export const dbName = new URL(process.env.DATABASE_URL).pathname.slice(1) || "neondb"
