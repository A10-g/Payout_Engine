import uuid
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Merchant(models.Model):
    external_id = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    name = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return self.name


class BankAccount(models.Model):
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="bank_accounts")
    label = models.CharField(max_length=100)
    account_holder_name = models.CharField(max_length=255)
    account_number_last4 = models.CharField(max_length=4)
    ifsc_code = models.CharField(max_length=20)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.label} ({self.account_number_last4})"


class Payout(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PROCESSING = "processing", "Processing"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="payouts")
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name="payouts")
    reference = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    amount_paise = models.BigIntegerField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    failure_reason = models.CharField(max_length=255, blank=True)
    attempt_count = models.PositiveSmallIntegerField(default=0)
    next_retry_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    ALLOWED_TRANSITIONS = {
        Status.PENDING: {Status.PROCESSING},
        Status.PROCESSING: {Status.COMPLETED, Status.FAILED},
        Status.COMPLETED: set(),
        Status.FAILED: set(),
    }

    class Meta:
        ordering = ["-created_at"]

    def clean(self) -> None:
        if self.amount_paise <= 0:
            raise ValidationError("Payout amount must be positive.")

    def can_transition_to(self, next_status: str) -> bool:
        return next_status in self.ALLOWED_TRANSITIONS[self.status]

    def transition_to(self, next_status: str, **updates) -> None:
        if not self.can_transition_to(next_status):
            raise ValidationError(f"Illegal payout transition: {self.status} -> {next_status}")
        self.status = next_status
        for field_name, value in updates.items():
            setattr(self, field_name, value)
        update_fields = ["status", "updated_at", *updates.keys()]
        self.save(update_fields=update_fields)

    @property
    def retry_delay_seconds(self) -> int:
        base = 30
        exponent = max(self.attempt_count - 1, 0)
        return base * (2 ** exponent)

    def mark_attempt_started(self) -> None:
        self.attempt_count += 1
        self.next_retry_at = timezone.now() + timedelta(seconds=self.retry_delay_seconds)
        self.save(update_fields=["attempt_count", "next_retry_at", "updated_at"])


class LedgerEntry(models.Model):
    class EntryType(models.TextChoices):
        CREDIT = "credit", "Credit"
        PAYOUT_HOLD = "payout_hold", "Payout Hold"
        PAYOUT_COMPLETION = "payout_completion", "Payout Completion"
        PAYOUT_REFUND = "payout_refund", "Payout Refund"

    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="ledger_entries")
    payout = models.ForeignKey(Payout, null=True, blank=True, on_delete=models.PROTECT, related_name="ledger_entries")
    entry_type = models.CharField(max_length=32, choices=EntryType.choices)
    amount_paise = models.BigIntegerField()
    available_delta_paise = models.BigIntegerField()
    held_delta_paise = models.BigIntegerField(default=0)
    description = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(check=Q(amount_paise__gt=0), name="ledger_amount_positive"),
            models.CheckConstraint(
                check=~(Q(available_delta_paise=0) & Q(held_delta_paise=0)),
                name="ledger_has_effect",
            ),
            models.UniqueConstraint(
                fields=["payout", "entry_type"],
                condition=Q(payout__isnull=False),
                name="unique_payout_entry_type",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.entry_type} {self.amount_paise}"


class IdempotencyKey(models.Model):
    merchant = models.ForeignKey(Merchant, on_delete=models.CASCADE, related_name="idempotency_keys")
    key = models.UUIDField()
    request_fingerprint = models.CharField(max_length=64)
    response_status_code = models.PositiveSmallIntegerField(null=True, blank=True)
    response_payload = models.JSONField(null=True, blank=True)
    payout = models.ForeignKey(Payout, null=True, blank=True, on_delete=models.SET_NULL, related_name="idempotency_records")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["merchant", "key"], name="unique_merchant_idempotency_key"),
        ]
        ordering = ["-created_at"]

    def is_expired(self) -> bool:
        return timezone.now() >= self.expires_at
