-- UNDO of 021_simulated_gateway.sql: back to the state after 020.
--
-- What it removes: the gateway functions, the gateway columns, and the audit rows of the gateway actions (the audit is
-- append-only, so its trigger is switched off for that one delete and on again). Checkouts made through the gateway are
-- removed as purchase rows too; their credits stay in credit_ledger (the ledger is never edited), and those ledger rows
-- simply lose their link to a purchase. Receipt rows are not touched.
--
-- Run only if the gateway purchases are not wanted any more. Safe to run twice.

BEGIN;

DROP FUNCTION IF EXISTS public.create_gateway_checkout(uuid, integer, double precision, text, timestamptz, text);
DROP FUNCTION IF EXISTS public.complete_gateway_purchase(text, text, text);
DROP FUNCTION IF EXISTS public.cancel_gateway_checkout(text, uuid);
DROP FUNCTION IF EXISTS public.expire_gateway_checkouts(timestamptz);

ALTER TABLE public.payment_audit DISABLE TRIGGER payment_audit_no_change;
DELETE FROM public.payment_audit WHERE payment_audit_action IN ('gateway_paid', 'gateway_cancelled', 'gateway_expired');
ALTER TABLE public.payment_audit ENABLE TRIGGER payment_audit_no_change;

DELETE FROM public.pymt_txn WHERE pymt_txn_gateway_session_id IS NOT NULL;

ALTER TABLE public.pymt_txn
    DROP COLUMN IF EXISTS pymt_txn_gateway_provider,
    DROP COLUMN IF EXISTS pymt_txn_gateway_session_id,
    DROP COLUMN IF EXISTS pymt_txn_gateway_status,
    DROP COLUMN IF EXISTS pymt_txn_gateway_method,
    DROP COLUMN IF EXISTS pymt_txn_gateway_return_to,
    DROP COLUMN IF EXISTS pymt_txn_gateway_expires_at,
    DROP COLUMN IF EXISTS pymt_txn_gateway_paid_at,
    DROP COLUMN IF EXISTS pymt_txn_gateway_event_id;

DO $$ DECLARE c record; BEGIN
    FOR c IN SELECT conname FROM pg_constraint
             WHERE conrelid = 'public.payment_audit'::regclass AND contype = 'c'
               AND pg_get_constraintdef(oid) LIKE '%payment_audit_action%' LOOP
        EXECUTE format('ALTER TABLE public.payment_audit DROP CONSTRAINT %I', c.conname);
    END LOOP;
    ALTER TABLE public.payment_audit ADD CONSTRAINT payment_audit_action_check
        CHECK (payment_audit_action IN ('submitted', 'approved', 'confirmed', 'rejected', 'failed'));
END $$;

COMMIT;
NOTIFY pgrst, 'reload schema';
