import threading
import uuid
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.test import TransactionTestCase, TestCase
from rest_framework.test import APIClient

from .models import BankAccount, LedgerEntry, Merchant, Payout
from .services import create_payout_request, get_ledger_balances


class PayoutIdempotencyTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.merchant = Merchant.objects.create(name="Idempotent Store")
        self.bank_account = BankAccount.objects.create(
            merchant=self.merchant,
            label="Primary",
            account_holder_name="Idempotent Store",
            account_number_last4="4242",
            ifsc_code="HDFC0004242",
        )
        LedgerEntry.objects.create(
            merchant=self.merchant,
            entry_type=LedgerEntry.EntryType.CREDIT,
            amount_paise=10000,
            available_delta_paise=10000,
            held_delta_paise=0,
            description="Initial credit",
        )

    @patch("payouts.services.async_task")
    def test_same_idempotency_key_returns_exact_same_response(self, async_task_mock):
        key = str(uuid.uuid4())
        payload = {"amount_paise": 5000, "bank_account_id": self.bank_account.id}
        headers = {"HTTP_IDEMPOTENCY_KEY": key, "HTTP_X_MERCHANT_ID": str(self.merchant.id)}

        with self.captureOnCommitCallbacks(execute=True):
            first_response = self.client.post("/api/v1/payouts", payload, format="json", **headers)
            second_response = self.client.post("/api/v1/payouts", payload, format="json", **headers)

        self.assertEqual(first_response.status_code, 201)
        self.assertEqual(second_response.status_code, 201)
        self.assertEqual(first_response.json(), second_response.json())
        self.assertEqual(Payout.objects.count(), 1)
        self.assertEqual(async_task_mock.call_count, 1)

        balances = get_ledger_balances(self.merchant)
        self.assertEqual(balances["available_balance"], 5000)
        self.assertEqual(balances["held_balance"], 5000)


class PayoutConcurrencyTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self):
        self.merchant = Merchant.objects.create(name="Concurrent Store")
        self.bank_account = BankAccount.objects.create(
            merchant=self.merchant,
            label="Primary",
            account_holder_name="Concurrent Store",
            account_number_last4="3131",
            ifsc_code="ICIC0003131",
        )
        LedgerEntry.objects.create(
            merchant=self.merchant,
            entry_type=LedgerEntry.EntryType.CREDIT,
            amount_paise=10000,
            available_delta_paise=10000,
            held_delta_paise=0,
            description="Initial credit",
        )

    def test_only_one_concurrent_payout_can_hold_funds(self):
        if connection.vendor != "postgresql":
            self.skipTest("Concurrency locking test requires PostgreSQL row locks.")

        barrier = threading.Barrier(2)
        results = []

        @patch("payouts.services.async_task")
        def worker(async_task_mock):
            close_old_connections()
            barrier.wait()
            result = create_payout_request(
                merchant_id=self.merchant.id,
                bank_account_id=self.bank_account.id,
                amount_paise=6000,
                idempotency_key=uuid.uuid4(),
            )
            results.append(result.status_code)
            close_old_connections()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertCountEqual(results, [201, 409])
        self.assertEqual(Payout.objects.count(), 1)

        balances = get_ledger_balances(Merchant.objects.get(pk=self.merchant.id))
        self.assertEqual(balances["available_balance"], 4000)
        self.assertEqual(balances["held_balance"], 6000)
