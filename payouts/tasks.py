from django_q.tasks import schedule
from django_q.models import Schedule

from .services import process_payout as process_payout_service
from .services import retry_stuck_payouts as retry_stuck_payouts_service


RETRY_SCHEDULE_NAME = "retry-stuck-payouts"



def process_payout(payout_id: int) -> None:
    process_payout_service(payout_id)



def retry_stuck_payouts() -> int:
    return retry_stuck_payouts_service()



def ensure_retry_schedule() -> None:
    if Schedule.objects.filter(name=RETRY_SCHEDULE_NAME).exists():
        return
    schedule(
        "payouts.tasks.retry_stuck_payouts",
        name=RETRY_SCHEDULE_NAME,
        schedule_type=Schedule.MINUTES,
        minutes=1,
        repeats=-1,
    )
