-- Undo for 022. This DELETES every saved template (the table). Empty the saved-templates bucket in the Storage page first if you also
-- want the files gone: Supabase does not let SQL drop a bucket that still holds files.
BEGIN;
DROP TABLE IF EXISTS public.saved_template;
COMMIT;
