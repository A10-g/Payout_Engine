from django.core.management.base import BaseCommand

from payouts.tasks import ensure_retry_schedule


class Command(BaseCommand):
    help = "Ensure the payout retry schedule exists."

    def handle(self, *args, **options):
        ensure_retry_schedule()
        self.stdout.write(self.style.SUCCESS("Retry schedule ensured."))
