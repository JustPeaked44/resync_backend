-- 019: payments wait for an administrator's approval before any credit is added.
--
-- Run in the Supabase SQL editor AFTER 018, BEFORE deploying the backend that uses it. It only ADDS things, so the backend that is
-- running now keeps working: its purchases create rows with pymt_txn_needs_review = false, which are unaffected.
--
-- Then grant your admin account (create it in the app first), replacing the email:
--
--   INSERT INTO public.admin_user (user_id, admin_user_note)
--   SELECT user_id, 'first admin' FROM public."user" WHERE user_email = 'ADMIN_EMAIL_HERE'
--   ON CONFLICT (user_id) DO NOTHING;
--
-- Undo notes are at the bottom of this file.

BEGIN;

-- ---------------------------------------------------------------------------------------------------------------------------
-- Who is an administrator. A table of its own, not a column on "user": a person can edit their own profile row, so a role
-- stored there could be self-granted. No policies, no grants to browsers, and the API itself can only READ it.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.admin_user (
    user_id              uuid PRIMARY KEY REFERENCES public."user"(user_id) ON DELETE CASCADE,
    admin_user_note      text,
    admin_user_created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE public.admin_user ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.admin_user FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON public.admin_user TO service_role;

-- ---------------------------------------------------------------------------------------------------------------------------
-- The verification request is the payment transaction itself.
-- pymt_txn_status: 'pending' -> 'paid' (approved) or 'rejected'. 'failed' stays for a purchase that never got recorded properly.
-- ---------------------------------------------------------------------------------------------------------------------------
ALTER TABLE public.pymt_txn
    ADD COLUMN IF NOT EXISTS pymt_txn_needs_review boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS pymt_txn_reviewed_by  uuid REFERENCES public."user"(user_id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS pymt_txn_reviewed_at  timestamptz,
    ADD COLUMN IF NOT EXISTS pymt_txn_reject_reason text;

-- One reference number can back only one payment that is waiting or approved (a rejected one may be sent again).
CREATE UNIQUE INDEX IF NOT EXISTS pymt_txn_reference_once
    ON public.pymt_txn (lower(btrim(pymt_txn_proof_reference)))
    WHERE pymt_txn_needs_review AND pymt_txn_status IN ('pending', 'paid') AND pymt_txn_proof_reference IS NOT NULL;
-- A card request has no reference: one waiting request per person and package, so a double click makes one request.
CREATE UNIQUE INDEX IF NOT EXISTS pymt_txn_one_pending_card
    ON public.pymt_txn (user_id, pymt_txn_credits)
    WHERE pymt_txn_needs_review AND pymt_txn_status = 'pending' AND pymt_txn_provider = 'card';
CREATE INDEX IF NOT EXISTS pymt_txn_review_queue
    ON public.pymt_txn (pymt_txn_status, pymt_txn_created_at DESC) WHERE pymt_txn_needs_review;

-- Browsers never write money tables: only the server (service role) does.
ALTER TABLE public.pymt_txn ENABLE ROW LEVEL SECURITY;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.pymt_txn FROM PUBLIC, anon, authenticated;
REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.credit_ledger FROM PUBLIC, anon, authenticated;

-- ---------------------------------------------------------------------------------------------------------------------------
-- Audit trail: what was submitted and what an administrator decided. Append only, even for the server.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.payment_audit (
    payment_audit_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    pymt_txn_id              uuid NOT NULL,          -- no foreign key: the trail outlives a deleted account
    user_id                  uuid NOT NULL,
    admin_id                 uuid,
    payment_audit_action     text NOT NULL CHECK (payment_audit_action IN ('submitted', 'approved', 'rejected')),
    payment_audit_credits    integer NOT NULL,
    payment_audit_amount     numeric(10, 2) NOT NULL,
    payment_audit_reason     text,
    payment_audit_created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS payment_audit_txn_idx ON public.payment_audit (pymt_txn_id, payment_audit_id);
ALTER TABLE public.payment_audit ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.payment_audit FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON public.payment_audit TO service_role;       -- rows are written only by the functions and trigger below

CREATE OR REPLACE FUNCTION public.payment_audit_is_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'AUDIT_APPEND_ONLY' USING ERRCODE = 'P0001';
END $$;
DROP TRIGGER IF EXISTS payment_audit_no_change ON public.payment_audit;
CREATE TRIGGER payment_audit_no_change BEFORE UPDATE OR DELETE ON public.payment_audit
    FOR EACH ROW EXECUTE FUNCTION public.payment_audit_is_append_only();

-- ---------------------------------------------------------------------------------------------------------------------------
-- A request under review cannot be tampered with: its amount, owner and proof never change, and its status changes only
-- through approve_payment / reject_payment below (they set resync.deciding for their own transaction).
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.guard_reviewed_payment() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.pymt_txn_needs_review THEN
            IF NEW.pymt_txn_status <> 'pending' OR NEW.pymt_txn_reviewed_by IS NOT NULL OR NEW.pymt_txn_reviewed_at IS NOT NULL THEN
                RAISE EXCEPTION 'PAYMENT_MUST_START_PENDING' USING ERRCODE = 'P0001';
            END IF;
        END IF;
        RETURN NEW;
    END IF;
    IF NOT OLD.pymt_txn_needs_review AND NOT NEW.pymt_txn_needs_review THEN
        RETURN NEW;                                   -- rows made before this migration behave as before
    END IF;
    IF NEW.pymt_txn_needs_review IS DISTINCT FROM OLD.pymt_txn_needs_review
       OR NEW.user_id IS DISTINCT FROM OLD.user_id
       OR NEW.pymt_txn_credits IS DISTINCT FROM OLD.pymt_txn_credits
       OR NEW.pymt_txn_amount IS DISTINCT FROM OLD.pymt_txn_amount
       OR NEW.pymt_txn_provider IS DISTINCT FROM OLD.pymt_txn_provider
       OR NEW.pymt_txn_proof_method IS DISTINCT FROM OLD.pymt_txn_proof_method
       OR NEW.pymt_txn_proof_reference IS DISTINCT FROM OLD.pymt_txn_proof_reference
       OR NEW.pymt_txn_proof_file_path IS DISTINCT FROM OLD.pymt_txn_proof_file_path
       OR NEW.pymt_txn_proof_payer_name IS DISTINCT FROM OLD.pymt_txn_proof_payer_name THEN
        RAISE EXCEPTION 'PAYMENT_IS_LOCKED' USING ERRCODE = 'P0001';
    END IF;
    IF (NEW.pymt_txn_status IS DISTINCT FROM OLD.pymt_txn_status
        OR NEW.pymt_txn_reviewed_at IS DISTINCT FROM OLD.pymt_txn_reviewed_at
        OR NEW.pymt_txn_reject_reason IS DISTINCT FROM OLD.pymt_txn_reject_reason)
       AND coalesce(current_setting('resync.deciding', true), '') <> NEW.pymt_txn_id::text THEN
        RAISE EXCEPTION 'PAYMENT_DECIDED_ONLY_BY_ADMIN' USING ERRCODE = 'P0001';
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS pymt_txn_guard ON public.pymt_txn;
CREATE TRIGGER pymt_txn_guard BEFORE INSERT OR UPDATE ON public.pymt_txn
    FOR EACH ROW EXECUTE FUNCTION public.guard_reviewed_payment();

CREATE OR REPLACE FUNCTION public.audit_submitted_payment() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF NEW.pymt_txn_needs_review THEN
        INSERT INTO public.payment_audit (pymt_txn_id, user_id, payment_audit_action, payment_audit_credits, payment_audit_amount)
        VALUES (NEW.pymt_txn_id, NEW.user_id, 'submitted', NEW.pymt_txn_credits, NEW.pymt_txn_amount);
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS pymt_txn_audit_submit ON public.pymt_txn;
CREATE TRIGGER pymt_txn_audit_submit AFTER INSERT ON public.pymt_txn
    FOR EACH ROW EXECUTE FUNCTION public.audit_submitted_payment();

-- ---------------------------------------------------------------------------------------------------------------------------
-- The old purchase function must never credit a request that is waiting for review.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.purchase_credits(p_user_id uuid, p_amount integer, p_pymt_txn_id uuid, p_idempotency_key text)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'public' AS $$
DECLARE v_balance integer; BEGIN
  IF p_amount <= 0 THEN RAISE EXCEPTION 'INVALID_AMOUNT' USING ERRCODE='P0001'; END IF;
  IF EXISTS (SELECT 1 FROM public.pymt_txn WHERE pymt_txn_id = p_pymt_txn_id AND pymt_txn_needs_review) THEN
    RAISE EXCEPTION 'PAYMENT_NEEDS_APPROVAL' USING ERRCODE='P0001';
  END IF;
  PERFORM 1 FROM public."user" WHERE user_id=p_user_id FOR UPDATE;
  SELECT credit_ledger_balance_after INTO v_balance FROM public.credit_ledger
    WHERE credit_ledger_idempotency_key=p_idempotency_key;
  IF FOUND THEN RETURN v_balance; END IF;
  v_balance:=public.get_credit_balance(p_user_id)+p_amount;
  INSERT INTO public.credit_ledger (user_id,credit_ledger_kind,credit_ledger_delta,credit_ledger_balance_after,pymt_txn_id,credit_ledger_idempotency_key)
  VALUES (p_user_id,'purchase',p_amount,v_balance,p_pymt_txn_id,p_idempotency_key);
  RETURN v_balance;
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- Approve: credits exactly once. The request row is locked, so two clicks or two admins queue behind each other; the second
-- one finds it already paid and adds nothing. The ledger's unique idempotency key is the last line of defence.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.approve_payment(p_admin_id uuid, p_pymt_txn_id uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'public' AS $$
DECLARE v_txn public.pymt_txn%ROWTYPE; v_balance integer; BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.admin_user WHERE user_id = p_admin_id) THEN
    RAISE EXCEPTION 'NOT_ADMIN' USING ERRCODE='P0001';
  END IF;
  SELECT * INTO v_txn FROM public.pymt_txn WHERE pymt_txn_id = p_pymt_txn_id FOR UPDATE;
  IF NOT FOUND OR NOT v_txn.pymt_txn_needs_review THEN RAISE EXCEPTION 'PAYMENT_NOT_FOUND' USING ERRCODE='P0001'; END IF;
  IF v_txn.user_id = p_admin_id THEN RAISE EXCEPTION 'OWN_PAYMENT' USING ERRCODE='P0001'; END IF;
  IF v_txn.pymt_txn_status = 'paid' THEN
    RETURN jsonb_build_object('status', 'paid', 'credited', false, 'balance', public.get_credit_balance(v_txn.user_id));
  END IF;
  IF v_txn.pymt_txn_status <> 'pending' THEN RAISE EXCEPTION 'ALREADY_DECIDED' USING ERRCODE='P0001'; END IF;
  PERFORM 1 FROM public."user" WHERE user_id = v_txn.user_id FOR UPDATE;
  v_balance := public.get_credit_balance(v_txn.user_id) + v_txn.pymt_txn_credits;
  INSERT INTO public.credit_ledger (user_id, credit_ledger_kind, credit_ledger_delta, credit_ledger_balance_after, pymt_txn_id,
                                    credit_ledger_idempotency_key, credit_ledger_note)
  VALUES (v_txn.user_id, 'purchase', v_txn.pymt_txn_credits, v_balance, p_pymt_txn_id,
          'purchase:' || p_pymt_txn_id::text, 'Payment approved');
  PERFORM set_config('resync.deciding', p_pymt_txn_id::text, true);
  UPDATE public.pymt_txn SET pymt_txn_status = 'paid', pymt_txn_reviewed_by = p_admin_id, pymt_txn_reviewed_at = now()
   WHERE pymt_txn_id = p_pymt_txn_id;
  PERFORM set_config('resync.deciding', '', true);
  INSERT INTO public.payment_audit (pymt_txn_id, user_id, admin_id, payment_audit_action, payment_audit_credits, payment_audit_amount)
  VALUES (p_pymt_txn_id, v_txn.user_id, p_admin_id, 'approved', v_txn.pymt_txn_credits, v_txn.pymt_txn_amount);
  RETURN jsonb_build_object('status', 'paid', 'credited', true, 'balance', v_balance);
END $$;

CREATE OR REPLACE FUNCTION public.reject_payment(p_admin_id uuid, p_pymt_txn_id uuid, p_reason text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'public' AS $$
DECLARE v_txn public.pymt_txn%ROWTYPE; v_reason text := btrim(coalesce(p_reason, '')); BEGIN
  IF NOT EXISTS (SELECT 1 FROM public.admin_user WHERE user_id = p_admin_id) THEN
    RAISE EXCEPTION 'NOT_ADMIN' USING ERRCODE='P0001';
  END IF;
  IF length(v_reason) < 3 OR length(v_reason) > 300 THEN RAISE EXCEPTION 'REASON_REQUIRED' USING ERRCODE='P0001'; END IF;
  SELECT * INTO v_txn FROM public.pymt_txn WHERE pymt_txn_id = p_pymt_txn_id FOR UPDATE;
  IF NOT FOUND OR NOT v_txn.pymt_txn_needs_review THEN RAISE EXCEPTION 'PAYMENT_NOT_FOUND' USING ERRCODE='P0001'; END IF;
  IF v_txn.user_id = p_admin_id THEN RAISE EXCEPTION 'OWN_PAYMENT' USING ERRCODE='P0001'; END IF;
  IF v_txn.pymt_txn_status <> 'pending' THEN RAISE EXCEPTION 'ALREADY_DECIDED' USING ERRCODE='P0001'; END IF;
  PERFORM set_config('resync.deciding', p_pymt_txn_id::text, true);
  UPDATE public.pymt_txn SET pymt_txn_status = 'rejected', pymt_txn_reviewed_by = p_admin_id, pymt_txn_reviewed_at = now(),
         pymt_txn_reject_reason = v_reason
   WHERE pymt_txn_id = p_pymt_txn_id;
  PERFORM set_config('resync.deciding', '', true);
  INSERT INTO public.payment_audit (pymt_txn_id, user_id, admin_id, payment_audit_action, payment_audit_credits, payment_audit_amount,
                                    payment_audit_reason)
  VALUES (p_pymt_txn_id, v_txn.user_id, p_admin_id, 'rejected', v_txn.pymt_txn_credits, v_txn.pymt_txn_amount, v_reason);
  RETURN jsonb_build_object('status', 'rejected', 'credited', false, 'balance', public.get_credit_balance(v_txn.user_id));
END $$;

-- Only the server may call the money functions.
REVOKE ALL ON FUNCTION public.approve_payment(uuid, uuid) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.reject_payment(uuid, uuid, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.purchase_credits(uuid, integer, uuid, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.guard_reviewed_payment() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.audit_submitted_payment() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.payment_audit_is_append_only() FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.approve_payment(uuid, uuid) TO service_role;
GRANT EXECUTE ON FUNCTION public.reject_payment(uuid, uuid, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.purchase_credits(uuid, integer, uuid, text) TO service_role;

COMMIT;
NOTIFY pgrst, 'reload schema';

-- UNDO (only before any review request exists):
--   DROP TRIGGER pymt_txn_guard ON public.pymt_txn; DROP TRIGGER pymt_txn_audit_submit ON public.pymt_txn;
--   DROP FUNCTION public.approve_payment(uuid, uuid), public.reject_payment(uuid, uuid, text), public.guard_reviewed_payment(),
--     public.audit_submitted_payment(); DROP TABLE public.payment_audit, public.admin_user;
--   DROP FUNCTION public.payment_audit_is_append_only();
--   ALTER TABLE public.pymt_txn DROP COLUMN pymt_txn_needs_review, DROP COLUMN pymt_txn_reviewed_by,
--     DROP COLUMN pymt_txn_reviewed_at, DROP COLUMN pymt_txn_reject_reason;
--   and recreate purchase_credits from 017.

-- ============================================================================================================
-- 020 follows (migrations/020_instant_credits.sql). Together: run this one file on a database that has 018.
-- ============================================================================================================

-- 020: credits are added when a purchase is made; an administrator reviews it afterwards.
--
-- Run AFTER 019 (the live database already has 019; do not edit 019). It only changes what 019 built, and it is safe to run
-- twice. If two review requests share a reference number, the script stops before changing anything and names them.
-- Undo notes are in migration_undo.sql.
--
-- Review states of a purchase (pymt_txn_review_state):
--   unreviewed   paid, waiting for an administrator to confirm or reject it
--   confirmed    an administrator confirmed it (no credits change)
--   rejected     an administrator rejected it: the unused credits of this purchase were taken back
--   not_required purchases before the review flow, and failed purchases (no credits were added)

BEGIN;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 1. Columns and constraints
-- ---------------------------------------------------------------------------------------------------------------------------
ALTER TABLE public.pymt_txn
    ADD COLUMN IF NOT EXISTS pymt_txn_review_state      text NOT NULL DEFAULT 'not_required',
    ADD COLUMN IF NOT EXISTS pymt_txn_credits_reversed  integer NOT NULL DEFAULT 0;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'pymt_txn_review_state_check') THEN
        ALTER TABLE public.pymt_txn ADD CONSTRAINT pymt_txn_review_state_check
            CHECK (pymt_txn_review_state IN ('not_required', 'unreviewed', 'confirmed', 'rejected'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'pymt_txn_credits_reversed_check') THEN
        ALTER TABLE public.pymt_txn ADD CONSTRAINT pymt_txn_credits_reversed_check CHECK (pymt_txn_credits_reversed >= 0);
    END IF;
END $$;

ALTER TABLE public.payment_audit
    ADD COLUMN IF NOT EXISTS payment_audit_credits_reversed integer NOT NULL DEFAULT 0;

-- The audit records the new actions: confirmed (no credits change) and failed (credits could not be added).
DO $$ DECLARE c record; BEGIN
    FOR c IN SELECT conname FROM pg_constraint
             WHERE conrelid = 'public.payment_audit'::regclass AND contype = 'c'
               AND pg_get_constraintdef(oid) LIKE '%payment_audit_action%' LOOP
        EXECUTE format('ALTER TABLE public.payment_audit DROP CONSTRAINT %I', c.conname);
    END LOOP;
    ALTER TABLE public.payment_audit ADD CONSTRAINT payment_audit_action_check
        CHECK (payment_audit_action IN ('submitted', 'approved', 'confirmed', 'rejected', 'failed'));
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 2. A reference number is used once across all review-flow purchases: trimmed, upper case, spaces and dashes removed.
--    Rejected purchases keep their reference too (owner decision 2026-12-12).
-- ---------------------------------------------------------------------------------------------------------------------------
DO $$ DECLARE dups text; BEGIN
    SELECT string_agg(ref, ', ') INTO dups FROM (
        SELECT regexp_replace(upper(pymt_txn_proof_reference), '[[:space:]-]', '', 'g') AS ref
        FROM public.pymt_txn
        WHERE pymt_txn_needs_review AND pymt_txn_proof_reference IS NOT NULL
        GROUP BY 1 HAVING count(*) > 1) found;
    IF dups IS NOT NULL THEN
        RAISE EXCEPTION 'DUPLICATE_REFERENCES: these reference numbers are used by more than one purchase, fix them and run this again: %', dups;
    END IF;
END $$;

DROP INDEX IF EXISTS public.pymt_txn_reference_once;
CREATE UNIQUE INDEX pymt_txn_reference_once
    ON public.pymt_txn (regexp_replace(upper(pymt_txn_proof_reference), '[[:space:]-]', '', 'g'))
    WHERE pymt_txn_needs_review AND pymt_txn_proof_reference IS NOT NULL;

-- A card purchase is credited at once now, so a waiting card request never exists: no limit on purchases.
DROP INDEX IF EXISTS public.pymt_txn_one_pending_card;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 3. The guard from 019, with the instant flow: a purchase is created pending and becomes paid in the same database call.
--    Its amount, owner and proof stay locked. Its status, review state and reviewer change only through the functions
--    below, which set resync.deciding to their own transaction id. Purchases from before the review flow are untouched.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.guard_reviewed_payment() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.pymt_txn_needs_review AND (NEW.pymt_txn_status <> 'pending' OR NEW.pymt_txn_review_state <> 'unreviewed'
           OR NEW.pymt_txn_reviewed_by IS NOT NULL OR NEW.pymt_txn_reviewed_at IS NOT NULL OR NEW.pymt_txn_credits_reversed <> 0) THEN
            RAISE EXCEPTION 'PAYMENT_MUST_START_PENDING' USING ERRCODE = 'P0001';
        END IF;
        RETURN NEW;
    END IF;
    IF NOT OLD.pymt_txn_needs_review AND NOT NEW.pymt_txn_needs_review THEN
        RETURN NEW;
    END IF;
    IF NEW.pymt_txn_needs_review IS DISTINCT FROM OLD.pymt_txn_needs_review
       OR NEW.user_id IS DISTINCT FROM OLD.user_id
       OR NEW.pymt_txn_credits IS DISTINCT FROM OLD.pymt_txn_credits
       OR NEW.pymt_txn_amount IS DISTINCT FROM OLD.pymt_txn_amount
       OR NEW.pymt_txn_provider IS DISTINCT FROM OLD.pymt_txn_provider
       OR NEW.pymt_txn_proof_method IS DISTINCT FROM OLD.pymt_txn_proof_method
       OR NEW.pymt_txn_proof_reference IS DISTINCT FROM OLD.pymt_txn_proof_reference
       OR NEW.pymt_txn_proof_file_path IS DISTINCT FROM OLD.pymt_txn_proof_file_path
       OR NEW.pymt_txn_proof_payer_name IS DISTINCT FROM OLD.pymt_txn_proof_payer_name THEN
        RAISE EXCEPTION 'PAYMENT_IS_LOCKED' USING ERRCODE = 'P0001';
    END IF;
    IF (NEW.pymt_txn_status IS DISTINCT FROM OLD.pymt_txn_status
        OR NEW.pymt_txn_review_state IS DISTINCT FROM OLD.pymt_txn_review_state
        OR NEW.pymt_txn_reviewed_by IS DISTINCT FROM OLD.pymt_txn_reviewed_by
        OR NEW.pymt_txn_reviewed_at IS DISTINCT FROM OLD.pymt_txn_reviewed_at
        OR NEW.pymt_txn_reject_reason IS DISTINCT FROM OLD.pymt_txn_reject_reason
        OR NEW.pymt_txn_credits_reversed IS DISTINCT FROM OLD.pymt_txn_credits_reversed)
       AND coalesce(current_setting('resync.deciding', true), '') <> NEW.pymt_txn_id::text THEN
        RAISE EXCEPTION 'PAYMENT_DECIDED_ONLY_BY_ADMIN' USING ERRCODE = 'P0001';
    END IF;
    RETURN NEW;
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 4. Adds the credits of one purchase, once. Locks the person's row; a repeat call returns the balance and adds nothing.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.add_purchase_credits(p_user_id uuid, p_credits integer, p_pymt_txn_id uuid)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_key text := 'purchase:' || p_pymt_txn_id::text; v_balance integer; BEGIN
    IF p_credits <= 0 THEN RAISE EXCEPTION 'INVALID_AMOUNT' USING ERRCODE = 'P0001'; END IF;
    PERFORM 1 FROM public."user" WHERE user_id = p_user_id FOR UPDATE;
    IF EXISTS (SELECT 1 FROM public.credit_ledger WHERE credit_ledger_idempotency_key = v_key) THEN
        RETURN public.get_credit_balance(p_user_id);
    END IF;
    v_balance := public.get_credit_balance(p_user_id) + p_credits;
    INSERT INTO public.credit_ledger (user_id, credit_ledger_kind, credit_ledger_delta, credit_ledger_balance_after, pymt_txn_id,
                                      credit_ledger_idempotency_key, credit_ledger_note)
    VALUES (p_user_id, 'purchase', p_credits, v_balance, p_pymt_txn_id, v_key, 'Credits bought');
    RETURN v_balance;
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 5. Submit: records the purchase and adds its credits in one database call. If the credits cannot be added, the purchase
--    is kept as 'failed' (no credits) and the function returns that result; a duplicate reference number raises an error
--    and nothing is saved.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.submit_instant_purchase(p_user_id uuid, p_pymt_txn_id uuid, p_credits integer, p_amount double precision,
    p_provider text, p_proof_method text, p_reference text, p_payer_name text, p_file_path text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_balance integer; v_error text; BEGIN
    -- Defense in depth: no card purchase, and every purchase carries its receipt. Nothing is saved when this raises.
    IF p_provider IS DISTINCT FROM 'gcash' AND p_provider IS DISTINCT FROM 'bank_transfer' THEN
        RAISE EXCEPTION 'PAYMENT_METHOD_NOT_ALLOWED' USING ERRCODE = 'P0001';
    END IF;
    IF coalesce(btrim(p_reference), '') = '' OR coalesce(btrim(p_file_path), '') = '' THEN
        RAISE EXCEPTION 'PROOF_REQUIRED' USING ERRCODE = 'P0001';
    END IF;
    INSERT INTO public.pymt_txn (pymt_txn_id, user_id, pymt_txn_status, pymt_txn_credits, pymt_txn_amount, pymt_txn_provider,
        pymt_txn_needs_review, pymt_txn_review_state, pymt_txn_proof_method, pymt_txn_proof_reference, pymt_txn_proof_payer_name,
        pymt_txn_proof_file_path, pymt_txn_proof_uploaded_at)
    VALUES (p_pymt_txn_id, p_user_id, 'pending', p_credits, p_amount, p_provider, true, 'unreviewed', p_proof_method, p_reference,
        p_payer_name, p_file_path, CASE WHEN p_file_path IS NOT NULL THEN now() END);

    BEGIN
        v_balance := public.add_purchase_credits(p_user_id, p_credits, p_pymt_txn_id);
    EXCEPTION WHEN OTHERS THEN
        v_error := SQLERRM;   -- the credit step is rolled back here; the purchase row below is kept
        PERFORM set_config('resync.deciding', p_pymt_txn_id::text, true);
        UPDATE public.pymt_txn SET pymt_txn_status = 'failed', pymt_txn_review_state = 'not_required' WHERE pymt_txn_id = p_pymt_txn_id;
        PERFORM set_config('resync.deciding', '', true);
        INSERT INTO public.payment_audit (pymt_txn_id, user_id, payment_audit_action, payment_audit_credits, payment_audit_amount, payment_audit_reason)
        VALUES (p_pymt_txn_id, p_user_id, 'failed', p_credits, p_amount, left(v_error, 500));
        RETURN jsonb_build_object('status', 'failed', 'credited', false, 'error', v_error);
    END;

    PERFORM set_config('resync.deciding', p_pymt_txn_id::text, true);
    UPDATE public.pymt_txn SET pymt_txn_status = 'paid' WHERE pymt_txn_id = p_pymt_txn_id;
    PERFORM set_config('resync.deciding', '', true);
    RETURN jsonb_build_object('status', 'paid', 'credited', true, 'balance', v_balance);
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 6. Confirm: the administrator has checked the purchase. Adds no credits. A second confirm changes nothing.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.confirm_payment(p_admin_id uuid, p_pymt_txn_id uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_txn public.pymt_txn%ROWTYPE; BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.admin_user WHERE user_id = p_admin_id) THEN
        RAISE EXCEPTION 'NOT_ADMIN' USING ERRCODE = 'P0001';
    END IF;
    SELECT * INTO v_txn FROM public.pymt_txn WHERE pymt_txn_id = p_pymt_txn_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'PAYMENT_NOT_FOUND' USING ERRCODE = 'P0001'; END IF;
    IF v_txn.user_id = p_admin_id THEN RAISE EXCEPTION 'OWN_PAYMENT' USING ERRCODE = 'P0001'; END IF;
    IF v_txn.pymt_txn_review_state = 'confirmed' THEN
        RETURN jsonb_build_object('status', 'paid', 'changed', false, 'credited', false, 'balance', public.get_credit_balance(v_txn.user_id));
    END IF;
    IF v_txn.pymt_txn_review_state = 'rejected' THEN RAISE EXCEPTION 'ALREADY_DECIDED' USING ERRCODE = 'P0001'; END IF;
    IF v_txn.pymt_txn_review_state <> 'unreviewed' THEN RAISE EXCEPTION 'NOT_REVIEWABLE' USING ERRCODE = 'P0001'; END IF;
    PERFORM set_config('resync.deciding', p_pymt_txn_id::text, true);
    UPDATE public.pymt_txn SET pymt_txn_review_state = 'confirmed', pymt_txn_reviewed_by = p_admin_id, pymt_txn_reviewed_at = now()
     WHERE pymt_txn_id = p_pymt_txn_id;
    PERFORM set_config('resync.deciding', '', true);
    INSERT INTO public.payment_audit (pymt_txn_id, user_id, admin_id, payment_audit_action, payment_audit_credits, payment_audit_amount)
    VALUES (p_pymt_txn_id, v_txn.user_id, p_admin_id, 'confirmed', v_txn.pymt_txn_credits, v_txn.pymt_txn_amount);
    RETURN jsonb_build_object('status', 'paid', 'changed', true, 'credited', false, 'balance', public.get_credit_balance(v_txn.user_id));
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 7. Reject: takes back min(credits of this purchase, the balance now). One ledger row (kind 'adjustment', the existing kind for
--    an administrator's correction: no 'refund', since no money goes back here, and no 'debit', which scans use). The reason is
--    kept. A second reject changes nothing and says so.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.reject_payment(p_admin_id uuid, p_pymt_txn_id uuid, p_reason text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path TO 'public' AS $$
DECLARE v_txn public.pymt_txn%ROWTYPE; v_reason text := btrim(coalesce(p_reason, '')); v_balance integer; v_take integer; BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.admin_user WHERE user_id = p_admin_id) THEN
        RAISE EXCEPTION 'NOT_ADMIN' USING ERRCODE = 'P0001';
    END IF;
    IF length(v_reason) < 3 OR length(v_reason) > 500 THEN RAISE EXCEPTION 'REASON_REQUIRED' USING ERRCODE = 'P0001'; END IF;
    SELECT * INTO v_txn FROM public.pymt_txn WHERE pymt_txn_id = p_pymt_txn_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'PAYMENT_NOT_FOUND' USING ERRCODE = 'P0001'; END IF;
    IF v_txn.user_id = p_admin_id THEN RAISE EXCEPTION 'OWN_PAYMENT' USING ERRCODE = 'P0001'; END IF;
    IF v_txn.pymt_txn_review_state = 'rejected' THEN
        RETURN jsonb_build_object('status', 'rejected', 'changed', false, 'credited', false,
                                  'credits_taken_back', v_txn.pymt_txn_credits_reversed, 'balance', public.get_credit_balance(v_txn.user_id));
    END IF;
    IF v_txn.pymt_txn_review_state = 'confirmed' THEN RAISE EXCEPTION 'ALREADY_DECIDED' USING ERRCODE = 'P0001'; END IF;
    IF v_txn.pymt_txn_review_state <> 'unreviewed' THEN RAISE EXCEPTION 'NOT_REVIEWABLE' USING ERRCODE = 'P0001'; END IF;
    PERFORM 1 FROM public."user" WHERE user_id = v_txn.user_id FOR UPDATE;
    v_balance := public.get_credit_balance(v_txn.user_id);
    v_take := least(v_txn.pymt_txn_credits, greatest(v_balance, 0));
    INSERT INTO public.credit_ledger (user_id, credit_ledger_kind, credit_ledger_delta, credit_ledger_balance_after, pymt_txn_id,
                                      credit_ledger_idempotency_key, credit_ledger_note)
    VALUES (v_txn.user_id, 'adjustment', -v_take, v_balance - v_take, p_pymt_txn_id, 'reject:' || p_pymt_txn_id::text,
            'Payment rejected: unused credits taken back');
    PERFORM set_config('resync.deciding', p_pymt_txn_id::text, true);
    UPDATE public.pymt_txn SET pymt_txn_status = 'rejected', pymt_txn_review_state = 'rejected', pymt_txn_reviewed_by = p_admin_id,
           pymt_txn_reviewed_at = now(), pymt_txn_reject_reason = v_reason, pymt_txn_credits_reversed = v_take
     WHERE pymt_txn_id = p_pymt_txn_id;
    PERFORM set_config('resync.deciding', '', true);
    INSERT INTO public.payment_audit (pymt_txn_id, user_id, admin_id, payment_audit_action, payment_audit_credits, payment_audit_amount,
                                      payment_audit_reason, payment_audit_credits_reversed)
    VALUES (p_pymt_txn_id, v_txn.user_id, p_admin_id, 'rejected', v_txn.pymt_txn_credits, v_txn.pymt_txn_amount, v_reason, v_take);
    RETURN jsonb_build_object('status', 'rejected', 'changed', true, 'credited', false, 'credits_taken_back', v_take,
                              'balance', v_balance - v_take);
END $$;

-- approve_payment (019) is replaced by confirm_payment. Nothing else called it.
DROP FUNCTION IF EXISTS public.approve_payment(uuid, uuid);

-- ---------------------------------------------------------------------------------------------------------------------------
-- 8. Purchases that 019 left waiting: a request never approved gets its credits now (as every purchase does at submit), and
--    the others get their review state. Runs once: only rows still 'not_required' are touched. Notices count them.
-- ---------------------------------------------------------------------------------------------------------------------------
DO $$ DECLARE rec record; v_count integer := 0; BEGIN
    FOR rec IN SELECT pymt_txn_id, user_id, pymt_txn_credits, pymt_txn_status, pymt_txn_reviewed_at
               FROM public.pymt_txn
               WHERE pymt_txn_needs_review AND pymt_txn_review_state = 'not_required'
               ORDER BY pymt_txn_created_at LOOP
        v_count := v_count + 1;
        PERFORM set_config('resync.deciding', rec.pymt_txn_id::text, true);
        IF rec.pymt_txn_status = 'pending' THEN
            PERFORM public.add_purchase_credits(rec.user_id, rec.pymt_txn_credits, rec.pymt_txn_id);
            UPDATE public.pymt_txn SET pymt_txn_status = 'paid', pymt_txn_review_state = 'unreviewed' WHERE pymt_txn_id = rec.pymt_txn_id;
        ELSIF rec.pymt_txn_status = 'paid' THEN
            UPDATE public.pymt_txn SET pymt_txn_review_state = CASE WHEN rec.pymt_txn_reviewed_at IS NULL THEN 'unreviewed' ELSE 'confirmed' END
             WHERE pymt_txn_id = rec.pymt_txn_id;
        ELSIF rec.pymt_txn_status = 'rejected' THEN
            UPDATE public.pymt_txn SET pymt_txn_review_state = 'rejected' WHERE pymt_txn_id = rec.pymt_txn_id;
        END IF;
        PERFORM set_config('resync.deciding', '', true);
    END LOOP;
    IF v_count > 0 THEN RAISE NOTICE 'Migration 020: % review request(s) from 019 were given their review state', v_count; END IF;
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 9. Only the server may call the money functions.
-- ---------------------------------------------------------------------------------------------------------------------------
REVOKE ALL ON FUNCTION public.add_purchase_credits(uuid, integer, uuid) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.submit_instant_purchase(uuid, uuid, integer, double precision, text, text, text, text, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.confirm_payment(uuid, uuid) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.reject_payment(uuid, uuid, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.submit_instant_purchase(uuid, uuid, integer, double precision, text, text, text, text, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.confirm_payment(uuid, uuid) TO service_role;
GRANT EXECUTE ON FUNCTION public.reject_payment(uuid, uuid, text) TO service_role;

COMMIT;
NOTIFY pgrst, 'reload schema';
