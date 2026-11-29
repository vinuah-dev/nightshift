"""Payment provider client. The provider here is a local fake with realistic behaviour."""
import random
import time

from . import config, logs

log = logs.get("payments")


class ProviderResponse:
    def __init__(self, status, body):
        self.status = status
        self.body = body


class FakeProvider:
    """Card ending 0002 is always declined (402). ~2% of calls fail transiently (503)."""

    def charge(self, card, amount):
        time.sleep(random.uniform(0.02, 0.05))
        if card.endswith("0002"):
            return ProviderResponse(402, {"error": "card_declined"})
        if random.random() < 0.02:
            return ProviderResponse(503, {"error": "provider_unavailable"})
        return ProviderResponse(200, {"charge_id": f"ch_{random.getrandbits(40):x}", "amount": amount})


provider = FakeProvider()


class PaymentError(RuntimeError):
    pass


def charge(order_id, amount, card):
    """Returns ('paid', charge_id) or ('declined', None). Raises PaymentError if the provider stays down."""
    for attempt in range(1, config.PAYMENT_MAX_RETRIES + 1):
        resp = provider.charge(card, amount)
        if resp.status == 200:
            return "paid", resp.body["charge_id"]
        if resp.status == 402:
            log.info("payment declined", extra={"order_id": order_id})
            return "declined", None
        log.warning("payment provider error, retrying",
                    extra={"order_id": order_id, "attempt": attempt, "status": resp.status})
        time.sleep(0.1 * attempt)
    raise PaymentError(f"payment provider unavailable after {config.PAYMENT_MAX_RETRIES} attempts")
