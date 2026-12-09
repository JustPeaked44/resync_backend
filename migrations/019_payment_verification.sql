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
