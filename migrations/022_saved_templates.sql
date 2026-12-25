-- 022: a student keeps several school templates (department format files) on the account, and can preview, rename, pick and delete them.
--
-- Run this yourself in the Supabase SQL editor. It only ADDS: one table, one private storage bucket. Nothing existing is changed or
-- removed, and it is safe to run twice. Scan reports keep their own copy of the headings they were checked against
-- (analysis_run), so deleting a saved template never changes or deletes a report.
--
-- The web app never talks to this table or bucket directly: the API (services/templates.py) does, as the server role, after checking the
-- caller's login. So row level security is on and no policy is given to anon or authenticated.

BEGIN;

CREATE TABLE IF NOT EXISTS public.saved_template (
    saved_template_id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                     uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    saved_template_name         text NOT NULL CHECK (char_length(btrim(saved_template_name)) BETWEEN 1 AND 120),
    saved_template_department   text CHECK (saved_template_department IS NULL OR char_length(saved_template_department) <= 120),
    saved_template_institution  text CHECK (saved_template_institution IS NULL OR char_length(saved_template_institution) <= 120),
    saved_template_file_name    text NOT NULL,
    saved_template_file_path    text NOT NULL,          -- in the saved-templates bucket: <user_id>/<saved_template_id>/<file name>
    saved_template_file_size    integer NOT NULL CHECK (saved_template_file_size >= 0),
    saved_template_content_type text NOT NULL,
    saved_template_chapters     jsonb NOT NULL DEFAULT '[]'::jsonb,   -- [{ "title": "...", "sections": ["..."] }], as read from the file
    saved_template_created_at   timestamptz NOT NULL DEFAULT now(),
    saved_template_updated_at   timestamptz NOT NULL DEFAULT now()
);

-- One name per student (ignoring capitals), so the list never has two templates that look the same.
CREATE UNIQUE INDEX IF NOT EXISTS saved_template_name_once
    ON public.saved_template (user_id, lower(btrim(saved_template_name)));
CREATE INDEX IF NOT EXISTS saved_template_by_user
    ON public.saved_template (user_id, saved_template_created_at DESC);

ALTER TABLE public.saved_template ENABLE ROW LEVEL SECURITY;
GRANT ALL ON public.saved_template TO service_role;

-- The uploaded files, private: only the API reads them, for the owner.
INSERT INTO storage.buckets (id, name, public)
VALUES ('saved-templates', 'saved-templates', false)
ON CONFLICT (id) DO UPDATE SET public = false;

COMMIT;
