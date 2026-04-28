import hashlib
import json
import random
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum, Value
from django.db.models.functions import Coalesce
from django.http import Http404
from django.utils import timezone
from django_q.tasks import async_task

from .models import BankAccount, IdempotencyKey, LedgerEntry, Merchant, Payout

IDEMPOTENCY_WINDOW = timedelta(hours=24)
MAX_PAYOUT_ATTEMPTS = 3


@dataclass
class ServiceResult:
    payload: dict
    status_code: int


class MerchantNotFound(Http404):
    pass


class InvalidBankAccount(Exception):
    pass



def get_merchant(merchant_id: int) -> Merchant:
    try:
        return Merchant.objects.get(pk=merchant_id)
    except Merchant.DoesNotExist as exc:
        raise MerchantNotFound("Merchant not found.") from exc



def parse_idempotency_key(raw_key: str) -> UUID:
    try:
        return UUID(raw_key)
    except (TypeError, ValueError) as exc:
        raise ValueError("Idempotency-Key must be a UUID.") from exc



def build_fingerprint(amount_paise: int, bank_account_id: int) -> str:
    payload = json.dumps({"amount_paise": amount_paise, "bank_account_id": bank_account_id}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()



def get_ledger_balances(merchant: Merchant) -> dict:
    totals = merchant.ledger_entries.aggregate(
        available_balance=Coalesce(Sum("available_delta_paise"), Value(0)),
        held_balance=Coalesce(Sum("held_delta_paise"), Value(0)),
    )
    totals["total_balance"] = totals["available_balance"] + totals["held_balance"]
    return totals



def serialize_payout(payout: Payout) -> dict:
    return {
        "id": payout.id,
        "reference": str(payout.reference),
        "merchant_id": payout.merchant_id,
        "bank_account_id": payout.bank_account_id,
        "amount_paise": payout.amount_paise,
        "status": payout.status,
        "failure_reason": payout.failure_reason,
        "attempt_count": payout.attempt_count,
        "created_at": payout.created_at.isoformat(),
        "updated_at": payout.updated_at.isoformat(),
    }



def serialize_ledger_entry(entry: LedgerEntry) -> dict:
    return {
        "id": entry.id,
        "entry_type": entry.entry_type,
        "amount_paise": entry.amount_paise,
        "available_delta_paise": entry.available_delta_paise,
        "held_delta_paise": entry.held_delta_paise,
        "description": entry.description,
        "created_at": entry.created_at.isoformat(),
    }



def list_merchants() -> list[dict]:
    merchants = []
    queryset = Merchant.objects.prefetch_related("bank_accounts").order_by("id")
    for merchant in queryset:
        merchants.append(
            {
                "id": merchant.id,
                "name": merchant.name,
                "external_id": str(merchant.external_id),
                "bank_accounts": [
                    {
                        "id": bank_account.id,
                        "label": bank_account.label,
                        "account_holder_name": bank_account.account_holder_name,
                        "account_number_last4": bank_account.account_number_last4,
                        "ifsc_code": bank_account.ifsc_code,
                    }
                    for bank_account in merchant.bank_accounts.filter(is_active=True).order_by("id")
                ],
            }
        )
    return merchants



def dashboard_payload(merchant: Merchant) -> dict:
    balances = get_ledger_balances(merchant)
    recent_entries = merchant.ledger_entries.order_by("-created_at", "-id")[:10]
    payouts = merchant.payouts.select_related("bank_account").order_by("-created_at")[:10]
    return {
        "merchant": {
            "id": merchant.id,
            "name": merchant.name,
            "external_id": str(merchant.external_id),
        },
        "balances": balances,
        "recent_ledger_entries": [serialize_ledger_entry(entry) for entry in recent_entries],
        "payouts": [
            {
                **serialize_payout(payout),
                "bank_account_label": payout.bank_account.label,
                "bank_account_last4": payout.bank_account.account_number_last4,
            }
            for payout in payouts
        ],
        "bank_accounts": [
            {
                "id": account.id,
                "label": account.label,
                "account_holder_name": account.account_holder_name,
                "account_number_last4": account.account_number_last4,
                "ifsc_code": account.ifsc_code,
            }
            for account in merchant.bank_accounts.filter(is_active=True).order_by("id")
        ],
    }



def create_payout_request(*, merchant_id: int, bank_account_id: int, amount_paise: int, idempotency_key: UUID) -> ServiceResult:
    fingerprint = build_fingerprint(amount_paise, bank_account_id)

    with transaction.atomic():
        try:
            merchant = Merchant.objects.select_for_update().get(pk=merchant_id)
        except Merchant.DoesNotExist as exc:
            raise MerchantNotFound("Merchant not found.") from exc

        idempotency_record = IdempotencyKey.objects.filter(merchant=merchant, key=idempotency_key).first()
        if idempotency_record and idempotency_record.is_expired():
            idempotency_record.delete()
            idempotency_record = None

        if idempotency_record:
            if idempotency_record.request_fingerprint != fingerprint:
                return ServiceResult(
                    payload={"detail": "Idempotency key already used for a different request."},
                    status_code=409,
                )
            return ServiceResult(
                payload=idempotency_record.response_payload,
                status_code=idempotency_record.response_status_code,
            )

        try:
            bank_account = BankAccount.objects.get(pk=bank_account_id, merchant=merchant, is_active=True)
        except BankAccount.DoesNotExist as exc:
            raise InvalidBankAccount("Bank account not found for merchant.") from exc

        idempotency_record = IdempotencyKey.objects.create(
            merchant=merchant,
            key=idempotency_key,
            request_fingerprint=fingerprint,
            expires_at=timezone.now() + IDEMPOTENCY_WINDOW,
        )

        balances = get_ledger_balances(merchant)
        if balances["available_balance"] < amount_paise:
            payload = {
                "detail": "Insufficient available balance.",
                "available_balance": balances["available_balance"],
            }
            idempotency_record.response_payload = payload
            idempotency_record.response_status_code = 409
            idempotency_record.save(update_fields=["response_payload", "response_status_code"])
            return ServiceResult(payload=payload, status_code=409)

        payout = Payout.objects.create(
            merchant=merchant,
            bank_account=bank_account,
            amount_paise=amount_paise,
            status=Payout.Status.PENDING,
        )
        LedgerEntry.objects.create(
            merchant=merchant,
            payout=payout,
            entry_type=LedgerEntry.EntryType.PAYOUT_HOLD,
            amount_paise=amount_paise,
            available_delta_paise=-amount_paise,
            held_delta_paise=amount_paise,
            description=f"Funds held for payout {payout.reference}",
        )

        payload = {"payout": serialize_payout(payout)}
        idempotency_record.payout = payout
        idempotency_record.response_payload = payload
        idempotency_record.response_status_code = 201
        idempotency_record.save(update_fields=["payout", "response_payload", "response_status_code"])

        transaction.on_commit(lambda: async_task("payouts.tasks.process_payout", payout.id))
        return ServiceResult(payload=payload, status_code=201)



def mark_payout_completed(payout_id: int) -> None:
    with transaction.atomic():
        payout = Payout.objects.select_for_update().select_related("merchant").get(pk=payout_id)
        if payout.status == Payout.Status.COMPLETED:
            return
        if payout.status != Payout.Status.PROCESSING:
            raise ValidationError(f"Cannot complete payout from state {payout.status}.")
        LedgerEntry.objects.create(
            merchant=payout.merchant,
            payout=payout,
            entry_type=LedgerEntry.EntryType.PAYOUT_COMPLETION,
            amount_paise=payout.amount_paise,
            available_delta_paise=0,
            held_delta_paise=-payout.amount_paise,
            description=f"Payout {payout.reference} settled successfully",
        )
        payout.transition_to(Payout.Status.COMPLETED, failure_reason="")



def mark_payout_failed(payout_id: int, reason: str) -> None:
    with transaction.atomic():
        payout = Payout.objects.select_for_update().select_related("merchant").get(pk=payout_id)
        if payout.status == Payout.Status.FAILED:
            return
        if payout.status != Payout.Status.PROCESSING:
            raise ValidationError(f"Cannot fail payout from state {payout.status}.")
        LedgerEntry.objects.create(
            merchant=payout.merchant,
            payout=payout,
            entry_type=LedgerEntry.EntryType.PAYOUT_REFUND,
            amount_paise=payout.amount_paise,
            available_delta_paise=payout.amount_paise,
            held_delta_paise=-payout.amount_paise,
            description=f"Payout {payout.reference} failed and funds were returned",
        )
        payout.transition_to(Payout.Status.FAILED, failure_reason=reason)



def process_payout(payout_id: int) -> None:
    should_fail_for_retries = False

    with transaction.atomic():
        payout = Payout.objects.select_for_update().get(pk=payout_id)
        if payout.status in {Payout.Status.COMPLETED, Payout.Status.FAILED}:
            return
        if payout.status == Payout.Status.PENDING:
            payout.transition_to(Payout.Status.PROCESSING)
        elif payout.status != Payout.Status.PROCESSING:
            raise ValidationError(f"Cannot process payout from state {payout.status}.")

        if payout.attempt_count >= MAX_PAYOUT_ATTEMPTS:
            should_fail_for_retries = True
        else:
            payout.mark_attempt_started()

    if should_fail_for_retries:
        mark_payout_failed(payout_id, "Max retry attempts exhausted.")
        return

    outcome = random.random()
    if outcome < 0.7:
        mark_payout_completed(payout_id)
        return
    if outcome < 0.9:
        mark_payout_failed(payout_id, "Simulated bank rejection.")
        return



def retry_stuck_payouts() -> int:
    now = timezone.now()
    count = 0
    payouts = Payout.objects.filter(status=Payout.Status.PROCESSING).order_by("id")
    for payout in payouts:
        threshold = payout.updated_at + timedelta(seconds=payout.retry_delay_seconds)
        if now < threshold or payout.next_retry_at > now:
            continue
        if payout.attempt_count >= MAX_PAYOUT_ATTEMPTS:
            mark_payout_failed(payout.id, "Max retry attempts exhausted.")
            count += 1
            continue
        async_task("payouts.tasks.process_payout", payout.id)
        count += 1
    return count
