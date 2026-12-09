-- The parts of the database that migration 019 builds on, as they are after migration 017, for tests on a local PostgreSQL.
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated NOLOGIN; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN CREATE ROLE service_role NOLOGIN BYPASSRLS; END IF;
END $$;
GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;
-- Supabase grants new public tables to these roles by default
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO anon, authenticated, service_role;

CREATE TABLE public."user" (
  user_id uuid PRIMARY KEY, user_first_name text, user_last_name text, user_email text);
CREATE TYPE public.credit_ledger_kind AS ENUM ('grant', 'purchase', 'debit', 'refund', 'adjustment');
CREATE TABLE public.pymt_txn (
  pymt_txn_id uuid PRIMARY KEY,
  user_id uuid NOT NULL REFERENCES public."user"(user_id) ON DELETE CASCADE,
  pymt_txn_status text NOT NULL DEFAULT 'pending',
  pymt_txn_credits integer,
  pymt_txn_amount numeric(10, 2),
  pymt_txn_provider text NOT NULL DEFAULT 'simulated',
  pymt_txn_created_at timestamptz NOT NULL DEFAULT now(),
  pymt_txn_proof_method text CHECK (pymt_txn_proof_method IS NULL OR pymt_txn_proof_method IN ('gcash', 'bank_transfer')),
  pymt_txn_proof_reference text,
  pymt_txn_proof_payer_name text,
  pymt_txn_proof_file_path text,
  pymt_txn_proof_uploaded_at timestamptz);
CREATE TABLE public.credit_ledger (
  credit_ledger_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES public."user"(user_id) ON DELETE CASCADE,
  credit_ledger_kind public.credit_ledger_kind NOT NULL,
  credit_ledger_delta integer NOT NULL,
  credit_ledger_balance_after integer NOT NULL,
  analysis_run_id uuid,
  pymt_txn_id uuid REFERENCES public.pymt_txn(pymt_txn_id) ON DELETE SET NULL,
  credit_ledger_idempotency_key text UNIQUE,
  credit_ledger_note text,
  credit_ledger_created_at timestamptz NOT NULL DEFAULT now());
ALTER TABLE public.credit_ledger ENABLE ROW LEVEL SECURITY;
CREATE FUNCTION public.get_credit_balance(p_user_id uuid) RETURNS integer
LANGUAGE sql STABLE SECURITY DEFINER SET search_path TO 'public' AS $$
  SELECT coalesce(sum(credit_ledger_delta),0)::integer FROM public.credit_ledger WHERE user_id=p_user_id
$$;
