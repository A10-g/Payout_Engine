import uuid

from django.core.management.base import BaseCommand
from django.db import transaction

from payouts.models import BankAccount, LedgerEntry, Merchant
from payouts.tasks import ensure_retry_schedule


SEED_DATA = [
    {
        "merchant_uuid": "5ff1bd28-0ce5-43da-9d86-705e8aa71488",
        "name": "Acme Foods",
        "bank_accounts": [
            {"label": "HDFC Primary", "holder": "Acme Foods Pvt Ltd", "last4": "1201", "ifsc": "HDFC0001201"},
        ],
        "credits": [250000, 180000, 95000],
    },
    {
        "merchant_uuid": "cfe36f99-7cb0-4187-976e-5e428ccab14c",
        "name": "BlueKart",
        "bank_accounts": [
            {"label": "ICICI Ops", "holder": "BlueKart Retail", "last4": "4402", "ifsc": "ICIC0004402"},
        ],
        "credits": [300000, 160000],
    },
    {
        "merchant_uuid": "bd17b813-64af-4b0f-a4f7-fa87683637e6",
        "name": "Northstar Labs",
        "bank_accounts": [
            {"label": "Axis Treasury", "holder": "Northstar Labs", "last4": "7788", "ifsc": "UTIB0007788"},
        ],
        "credits": [500000, 210000, 140000],
    },
]


class Command(BaseCommand):
    help = "Seed merchants, bank accounts, credits, and the retry schedule."

    @transaction.atomic
    def handle(self, *args, **options):
        for merchant_seed in SEED_DATA:
            merchant, _ = Merchant.objects.get_or_create(
                external_id=uuid.UUID(merchant_seed["merchant_uuid"]),
                defaults={"name": merchant_seed["name"]},
            )
            if merchant.name != merchant_seed["name"]:
                merchant.name = merchant_seed["name"]
                merchant.save(update_fields=["name"])

            for account_seed in merchant_seed["bank_accounts"]:
                BankAccount.objects.get_or_create(
                    merchant=merchant,
                    label=account_seed["label"],
                    defaults={
                        "account_holder_name": account_seed["holder"],
                        "account_number_last4": account_seed["last4"],
                        "ifsc_code": account_seed["ifsc"],
                    },
                )

            if not merchant.ledger_entries.filter(entry_type=LedgerEntry.EntryType.CREDIT).exists():
                for index, amount in enumerate(merchant_seed["credits"], start=1):
                    LedgerEntry.objects.create(
                        merchant=merchant,
                        entry_type=LedgerEntry.EntryType.CREDIT,
                        amount_paise=amount,
                        available_delta_paise=amount,
                        held_delta_paise=0,
                        description=f"Seed credit {index} for {merchant.name}",
                    )

        ensure_retry_schedule()
        self.stdout.write(self.style.SUCCESS("Seeded merchants and ensured retry schedule."))
