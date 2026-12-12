-- UNDO of 020_instant_credits.sql: puts back what 019 had. Run in the Supabase SQL editor.
--
-- It refuses to run while any review request exists (a purchase with needs_review = true): undoing 020 then would lose
-- that purchase's review state and its reversal record. Undo of 019 itself is in the 019 file's notes.
-- Every step uses IF EXISTS or CREATE OR REPLACE, so it can be run again after it has succeeded.

BEGIN;

DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM public.pymt_txn WHERE pymt_txn_needs_review) THEN
        RAISE EXCEPTION 'UNDO_REFUSED: review requests exist; undoing 020 now would lose their review state and reversals';
    END IF;
END $$;

-- The 020 functions. Their signatures must match exactly.
DROP FUNCTION IF EXISTS public.submit_instant_purchase(uuid, uuid, integer, double precision, text, text, text, text, text);
DROP FUNCTION IF EXISTS public.confirm_payment(uuid, uuid);
DROP FUNCTION IF EXISTS public.add_purchase_credits(uuid, integer, uuid);

-- Back to 019's guard.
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
        OR NEW.pymt_txn_reviewed_at IS DISTINCT FROM OLD.pymt_txn_reviewed_at
        OR NEW.pymt_txn_reject_reason IS DISTINCT FROM OLD.pymt_txn_reject_reason)
       AND coalesce(current_setting('resync.deciding', true), '') <> NEW.pymt_txn_id::text THEN
        RAISE EXCEPTION 'PAYMENT_DECIDED_ONLY_BY_ADMIN' USING ERRCODE = 'P0001';
    END IF;
    RETURN NEW;
END $$;

-- Back to 019's reject (reason 3 to 300 characters, no reversal) and approve.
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

REVOKE ALL ON FUNCTION public.approve_payment(uuid, uuid) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.reject_payment(uuid, uuid, text) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.approve_payment(uuid, uuid) TO service_role;
GRANT EXECUTE ON FUNCTION public.reject_payment(uuid, uuid, text) TO service_role;

-- Back to 019's reference index and card index.
DROP INDEX IF EXISTS public.pymt_txn_reference_once;
CREATE UNIQUE INDEX pymt_txn_reference_once ON public.pymt_txn (lower(btrim(pymt_txn_proof_reference)))
    WHERE pymt_txn_needs_review AND pymt_txn_status IN ('pending', 'paid') AND pymt_txn_proof_reference IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS pymt_txn_one_pending_card ON public.pymt_txn (user_id, pymt_txn_credits)
    WHERE pymt_txn_needs_review AND pymt_txn_status = 'pending' AND pymt_txn_provider = 'card';

-- Back to 019's audit actions; no audit row can carry the 020-only actions (the refusal above guarantees it).
ALTER TABLE public.payment_audit DROP COLUMN IF EXISTS payment_audit_credits_reversed;
DO $$ DECLARE c record; BEGIN
    FOR c IN SELECT conname FROM pg_constraint
             WHERE conrelid = 'public.payment_audit'::regclass AND contype = 'c'
               AND pg_get_constraintdef(oid) LIKE '%payment_audit_action%' LOOP
        EXECUTE format('ALTER TABLE public.payment_audit DROP CONSTRAINT %I', c.conname);
    END LOOP;
    ALTER TABLE public.payment_audit ADD CONSTRAINT payment_audit_action_check
        CHECK (payment_audit_action IN ('submitted', 'approved', 'rejected'));
END $$;

ALTER TABLE public.pymt_txn DROP COLUMN IF EXISTS pymt_txn_review_state, DROP COLUMN IF EXISTS pymt_txn_credits_reversed;

COMMIT;
NOTIFY pgrst, 'reload schema';
