# EXPLAINER

## 1. The Ledger

Balance calculation query:

```python
totals = merchant.ledger_entries.aggregate(
    available_balance=Coalesce(Sum("available_delta_paise"), Value(0)),
    held_balance=Coalesce(Sum("held_delta_paise"), Value(0)),
)
totals["total_balance"] = totals["available_balance"] + totals["held_balance"]
```

Why this model:

- All money is stored as integer paise in `BigIntegerField` columns.
- Credits, payout holds, payout completions, and payout refunds are all ledger entries.
- A hold moves money from available to held with one row: `available_delta_paise = -amount`, `held_delta_paise = +amount`.
- A completion removes held money from the merchant balance with one row: `held_delta_paise = -amount`.
- A failed payout returns funds atomically with one refund row: `available_delta_paise = +amount`, `held_delta_paise = -amount`.
- The dashboard never trusts Python-side cached totals. It aggregates from the database every time.

## 2. The Lock

Exact code that prevents two concurrent payouts from overdrawing:

```python
with transaction.atomic():
    merchant = Merchant.objects.select_for_update().get(pk=merchant_id)
    balances = get_ledger_balances(merchant)
    if balances["available_balance"] < amount_paise:
        ... reject ...

    payout = Payout.objects.create(...)
    LedgerEntry.objects.create(
        merchant=merchant,
        payout=payout,
        entry_type=LedgerEntry.EntryType.PAYOUT_HOLD,
        amount_paise=amount_paise,
        available_delta_paise=-amount_paise,
        held_delta_paise=amount_paise,
        ...
    )
```

What primitive it relies on:

- `select_for_update()` issues a row-level lock on the merchant row.
- In PostgreSQL that means the second payout request for the same merchant waits until the first transaction commits or rolls back.
- When the second request finally runs, the hold ledger entry from the first request is already visible, so the balance aggregate sees the reduced available balance and cleanly rejects the overdraft.

## 3. The Idempotency

How the system knows it has seen a key before:

- `IdempotencyKey` stores `(merchant, key)` under a unique constraint.
- The row also stores a request fingerprint, the original response body, the original response status code, and an expiry timestamp 24 hours in the future.

What happens if the first request is in flight when the second arrives:

- The payout creation path locks the merchant row before checking the idempotency table.
- The second request for the same merchant waits on that lock.
- By the time it continues, the first request has already stored the response payload in `IdempotencyKey`, so the second request returns the exact same JSON and status code without creating another payout.

## 4. The State Machine

Where `failed -> completed` is blocked:

```python
ALLOWED_TRANSITIONS = {
    Status.PENDING: {Status.PROCESSING},
    Status.PROCESSING: {Status.COMPLETED, Status.FAILED},
    Status.COMPLETED: set(),
    Status.FAILED: set(),
}


def transition_to(self, next_status: str, **updates) -> None:
    if not self.can_transition_to(next_status):
        raise ValidationError(f"Illegal payout transition: {self.status} -> {next_status}")
```

That check lives in `payouts/models.py`, and both completion and failure paths call it through `mark_payout_completed()` / `mark_payout_failed()`.

## 5. The AI Audit

One specific bad AI draft I caught:

```python
merchant = Merchant.objects.get(pk=merchant_id)
balances = get_ledger_balances(merchant)
if balances["available_balance"] < amount_paise:
    return reject()

payout = Payout.objects.create(...)
LedgerEntry.objects.create(... hold entry ...)
```

Why it was wrong:

- That is a classic check-then-act race.
- Two concurrent `6000` paise payout requests against a `10000` paise balance could both read `10000` before either hold row is inserted.
- Both would pass the check and overdraw the merchant.

What I replaced it with:

```python
with transaction.atomic():
    merchant = Merchant.objects.select_for_update().get(pk=merchant_id)
    balances = get_ledger_balances(merchant)
    if balances["available_balance"] < amount_paise:
        return reject()
    ... create payout and hold entry inside the same transaction ...
```

The important fix was not stylistic. It was the database lock.
