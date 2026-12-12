-- Live announcements board (Neon Realtime). Primary key = stable replica identity; no RLS.
CREATE TABLE IF NOT EXISTS public.announcements (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title       text        NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
