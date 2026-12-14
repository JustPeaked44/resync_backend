-- 021: credits are bought through a checkout session, paid in test mode (a simulated, PayMongo-style gateway).
--
-- Run AFTER 019 and 020. It only ADDS: new nullable columns on public.pymt_txn, one wider check on payment_audit, and four
-- functions. Old receipt rows keep every value they have. Safe to run twice. Undo: 021_simulated_gateway_undo.sql.
--
-- Gateway states of a checkout (pymt_txn_gateway_status):
--   pending    created, waiting for the student to pay (or cancel); pymt_txn_status 'pending'
--   paid       the signed payment event was verified and the credits were added once; pymt_txn_status 'paid'
--   cancelled  the student cancelled before paying; no credits; pymt_txn_status 'failed'
--   expired    not paid before pymt_txn_gateway_expires_at; no credits; pymt_txn_status 'failed'
--
-- pymt_txn_provider is NOT used for the gateway: 019/020 use it for the receipt method (gcash, bank_transfer). The gateway
-- provider has its own column, pymt_txn_gateway_provider.

BEGIN;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 1. Columns, all nullable: receipt rows have none of them.
-- ---------------------------------------------------------------------------------------------------------------------------
ALTER TABLE public.pymt_txn
    ADD COLUMN IF NOT EXISTS pymt_txn_gateway_provider   text,
    ADD COLUMN IF NOT EXISTS pymt_txn_gateway_session_id text,
    ADD COLUMN IF NOT EXISTS pymt_txn_gateway_status     text,
    ADD COLUMN IF NOT EXISTS pymt_txn_gateway_method     text,
    ADD COLUMN IF NOT EXISTS pymt_txn_gateway_return_to  text,
    ADD COLUMN IF NOT EXISTS pymt_txn_gateway_expires_at timestamptz,
    ADD COLUMN IF NOT EXISTS pymt_txn_gateway_paid_at    timestamptz,
    ADD COLUMN IF NOT EXISTS pymt_txn_gateway_event_id   text;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'pymt_txn_gateway_provider_check') THEN
        ALTER TABLE public.pymt_txn ADD CONSTRAINT pymt_txn_gateway_provider_check
            CHECK (pymt_txn_gateway_provider IS NULL OR pymt_txn_gateway_provider IN ('simulated'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'pymt_txn_gateway_status_check') THEN
        ALTER TABLE public.pymt_txn ADD CONSTRAINT pymt_txn_gateway_status_check
            CHECK (pymt_txn_gateway_status IS NULL OR pymt_txn_gateway_status IN ('pending', 'paid', 'cancelled', 'expired'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'pymt_txn_gateway_method_check') THEN
        ALTER TABLE public.pymt_txn ADD CONSTRAINT pymt_txn_gateway_method_check
            CHECK (pymt_txn_gateway_method IS NULL OR pymt_txn_gateway_method IN ('gcash', 'maya', 'card'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'pymt_txn_gateway_return_to_check') THEN
        ALTER TABLE public.pymt_txn ADD CONSTRAINT pymt_txn_gateway_return_to_check
            CHECK (pymt_txn_gateway_return_to IS NULL OR pymt_txn_gateway_return_to IN ('web', 'app'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'pymt_txn_gateway_session_required_check') THEN
        ALTER TABLE public.pymt_txn ADD CONSTRAINT pymt_txn_gateway_session_required_check
            CHECK (pymt_txn_gateway_status IS NULL OR pymt_txn_gateway_session_id IS NOT NULL);
    END IF;
END $$;

-- One checkout session is one purchase, and one payment event is used once.
CREATE UNIQUE INDEX IF NOT EXISTS pymt_txn_gateway_session_once
    ON public.pymt_txn (pymt_txn_gateway_session_id) WHERE pymt_txn_gateway_session_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS pymt_txn_gateway_event_once
    ON public.pymt_txn (pymt_txn_gateway_event_id) WHERE pymt_txn_gateway_event_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS pymt_txn_gateway_expiry
    ON public.pymt_txn (pymt_txn_gateway_expires_at) WHERE pymt_txn_gateway_status = 'pending';

-- ---------------------------------------------------------------------------------------------------------------------------
-- 2. The audit trail gets the gateway actions. Old actions stay allowed, so old rows still pass the check.
-- ---------------------------------------------------------------------------------------------------------------------------
DO $$ DECLARE c record; BEGIN
    FOR c IN SELECT conname FROM pg_constraint
             WHERE conrelid = 'public.payment_audit'::regclass AND contype = 'c'
               AND pg_get_constraintdef(oid) LIKE '%payment_audit_action%' LOOP
        EXECUTE format('ALTER TABLE public.payment_audit DROP CONSTRAINT %I', c.conname);
    END LOOP;
    ALTER TABLE public.payment_audit ADD CONSTRAINT payment_audit_action_check
        CHECK (payment_audit_action IN ('submitted', 'approved', 'confirmed', 'rejected', 'failed',
                                        'gateway_paid', 'gateway_cancelled', 'gateway_expired'));
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 3. Create a checkout: a pending purchase with no credits. The server passes the credits and amount from its package list.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.create_gateway_checkout(p_user_id uuid, p_credits integer, p_amount double precision,
    p_session_id text, p_expires_at timestamptz, p_return_to text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_txn_id uuid := gen_random_uuid(); BEGIN
    IF p_credits IS NULL OR p_credits <= 0 OR p_amount IS NULL OR p_amount <= 0 THEN
        RAISE EXCEPTION 'INVALID_AMOUNT' USING ERRCODE = 'P0001';
    END IF;
    IF p_return_to NOT IN ('web', 'app') THEN RAISE EXCEPTION 'INVALID_RETURN' USING ERRCODE = 'P0001'; END IF;
    INSERT INTO public.pymt_txn (pymt_txn_id, user_id, pymt_txn_status, pymt_txn_credits, pymt_txn_amount,
        pymt_txn_gateway_provider, pymt_txn_gateway_session_id, pymt_txn_gateway_status, pymt_txn_gateway_return_to,
        pymt_txn_gateway_expires_at)
    VALUES (v_txn_id, p_user_id, 'pending', p_credits, p_amount, 'simulated', p_session_id, 'pending', p_return_to,
        p_expires_at);
    RETURN jsonb_build_object('pymt_txn_id', v_txn_id, 'status', 'pending');
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 4. Complete a payment. Locks the checkout; adds its credits through the ledger (once: add_purchase_credits is keyed by the
--    purchase, and a paid checkout returns at once). Refuses cancelled, expired and unknown checkouts. One transaction, so a
--    failure in the credit step leaves the checkout pending.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.complete_gateway_purchase(p_session_id text, p_event_id text, p_method text)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v public.pymt_txn%ROWTYPE; v_balance integer; BEGIN
    SELECT * INTO v FROM public.pymt_txn WHERE pymt_txn_gateway_session_id = p_session_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'SESSION_NOT_FOUND' USING ERRCODE = 'P0001'; END IF;
    IF v.pymt_txn_gateway_status = 'paid' THEN
        RETURN jsonb_build_object('pymt_txn_id', v.pymt_txn_id, 'status', 'paid', 'credited', false,
                                  'balance', public.get_credit_balance(v.user_id));
    END IF;
    IF v.pymt_txn_gateway_status = 'cancelled' THEN RAISE EXCEPTION 'SESSION_CANCELLED' USING ERRCODE = 'P0001'; END IF;
    IF v.pymt_txn_gateway_status = 'expired' OR v.pymt_txn_gateway_expires_at <= now() THEN
        RAISE EXCEPTION 'SESSION_EXPIRED' USING ERRCODE = 'P0001';
    END IF;
    IF p_method NOT IN ('gcash', 'maya', 'card') THEN RAISE EXCEPTION 'METHOD_NOT_ALLOWED' USING ERRCODE = 'P0001'; END IF;
    IF coalesce(btrim(p_event_id), '') = '' THEN RAISE EXCEPTION 'EVENT_REQUIRED' USING ERRCODE = 'P0001'; END IF;

    v_balance := public.add_purchase_credits(v.user_id, v.pymt_txn_credits, v.pymt_txn_id);
    UPDATE public.pymt_txn SET pymt_txn_gateway_status = 'paid', pymt_txn_gateway_method = p_method,
           pymt_txn_gateway_paid_at = now(), pymt_txn_gateway_event_id = p_event_id, pymt_txn_status = 'paid'
     WHERE pymt_txn_id = v.pymt_txn_id;
    INSERT INTO public.payment_audit (pymt_txn_id, user_id, admin_id, payment_audit_action, payment_audit_credits, payment_audit_amount)
    VALUES (v.pymt_txn_id, v.user_id, NULL, 'gateway_paid', v.pymt_txn_credits, v.pymt_txn_amount);
    RETURN jsonb_build_object('pymt_txn_id', v.pymt_txn_id, 'status', 'paid', 'credited', true, 'balance', v_balance);
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 5. Cancel by the owner. A paid checkout cannot be cancelled. A cancelled or expired one changes nothing.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.cancel_gateway_checkout(p_session_id text, p_user_id uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v public.pymt_txn%ROWTYPE; v_status text; BEGIN
    SELECT * INTO v FROM public.pymt_txn WHERE pymt_txn_gateway_session_id = p_session_id FOR UPDATE;
    IF NOT FOUND OR v.user_id <> p_user_id THEN RAISE EXCEPTION 'SESSION_NOT_FOUND' USING ERRCODE = 'P0001'; END IF;
    IF v.pymt_txn_gateway_status = 'paid' THEN RAISE EXCEPTION 'ALREADY_PAID' USING ERRCODE = 'P0001'; END IF;
    IF v.pymt_txn_gateway_status IN ('cancelled', 'expired') THEN
        RETURN jsonb_build_object('pymt_txn_id', v.pymt_txn_id, 'status', v.pymt_txn_gateway_status, 'changed', false);
    END IF;
    v_status := CASE WHEN v.pymt_txn_gateway_expires_at <= now() THEN 'expired' ELSE 'cancelled' END;
    UPDATE public.pymt_txn SET pymt_txn_gateway_status = v_status, pymt_txn_status = 'failed'
     WHERE pymt_txn_id = v.pymt_txn_id;
    INSERT INTO public.payment_audit (pymt_txn_id, user_id, payment_audit_action, payment_audit_credits, payment_audit_amount)
    VALUES (v.pymt_txn_id, v.user_id, 'gateway_' || v_status, v.pymt_txn_credits, v.pymt_txn_amount);
    RETURN jsonb_build_object('pymt_txn_id', v.pymt_txn_id, 'status', v_status, 'changed', true);
END $$;

-- ---------------------------------------------------------------------------------------------------------------------------
-- 6. Expire pending checkouts past their time. Returns how many. The server calls it before it reads or pays a checkout.
-- ---------------------------------------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.expire_gateway_checkouts(p_now timestamptz)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_count integer; BEGIN
    WITH expired AS (
        UPDATE public.pymt_txn SET pymt_txn_gateway_status = 'expired', pymt_txn_status = 'failed'
         WHERE pymt_txn_gateway_status = 'pending' AND pymt_txn_gateway_expires_at <= p_now
        RETURNING pymt_txn_id, user_id, pymt_txn_credits, pymt_txn_amount)
    INSERT INTO public.payment_audit (pymt_txn_id, user_id, payment_audit_action, payment_audit_credits, payment_audit_amount)
    SELECT pymt_txn_id, user_id, 'gateway_expired', pymt_txn_credits, pymt_txn_amount FROM expired;
    GET DIAGNOSTICS v_count = ROW_COUNT;
    RETURN v_count;
END $$;

-- Only the server may call these.
REVOKE ALL ON FUNCTION public.create_gateway_checkout(uuid, integer, double precision, text, timestamptz, text)
    FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.complete_gateway_purchase(text, text, text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.cancel_gateway_checkout(text, uuid) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.expire_gateway_checkouts(timestamptz) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.create_gateway_checkout(uuid, integer, double precision, text, timestamptz, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.complete_gateway_purchase(text, text, text) TO service_role;
GRANT EXECUTE ON FUNCTION public.cancel_gateway_checkout(text, uuid) TO service_role;
GRANT EXECUTE ON FUNCTION public.expire_gateway_checkouts(timestamptz) TO service_role;

COMMIT;
NOTIFY pgrst, 'reload schema';
