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
