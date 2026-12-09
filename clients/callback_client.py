"""EmulatingCallbackClient: pushes product batches to CDMS webhook (step 5).

Should deliberately resend duplicates and retry on 5xx/timeout to exercise idempotency.
"""
import os

CDMS_URL = os.getenv("CDMS_URL", "http://localhost:8000")


def main() -> None:
    print(f"[callback-client] TODO(step 5): push to {CDMS_URL}/webhooks/products")


if __name__ == "__main__":
    main()
