from services.payments import _summary


def test_totals_count_only_purchases_whose_credits_were_added():
    rows = [
        {"pymt_txn_status": "paid", "pymt_txn_credits": 5, "pymt_txn_amount": 125},       # simulated checkout, paid
        {"pymt_txn_status": "approved", "pymt_txn_credits": 1, "pymt_txn_amount": 25},    # old receipt purchase, kept
        {"pymt_txn_status": "pending", "pymt_txn_credits": 20, "pymt_txn_amount": 450},   # checkout not paid yet
        {"pymt_txn_status": "failed", "pymt_txn_credits": 50, "pymt_txn_amount": 1000},   # cancelled or expired checkout
        {"pymt_txn_status": "rejected", "pymt_txn_credits": 1, "pymt_txn_amount": 25},    # old receipt purchase taken back
    ]
    assert _summary(rows) == {"count": 2, "credits": 6, "amount": 150.0}
