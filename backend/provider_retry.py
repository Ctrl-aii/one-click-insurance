"""One retry for transient, read-only provider work, within the original time limit."""
import errno
import socket
import ssl
import time
from urllib.error import HTTPError, URLError


def retry_delay(error):
    if isinstance(error, HTTPError):
        if error.code not in {502, 503, 504}:
            return None
        after = (error.headers or {}).get("Retry-After")
        if after is not None:
            # Longer/date-valued hints belong to an explicit later retry, not this turn.
            if str(after).strip() not in {"0", "1"}:
                return None
            return max(.15, float(after))
        return .15
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, ssl.SSLError):
        return None
    if isinstance(reason, (TimeoutError, ConnectionResetError, ConnectionRefusedError, ConnectionAbortedError)):
        return .15
    if isinstance(reason, OSError) and reason.errno in {socket.EAI_AGAIN, errno.ENETUNREACH, errno.EHOSTUNREACH}:
        return .15
    return None


class RequestBudget:
    def __init__(self, seconds):
        self.deadline = time.monotonic() + seconds
        self.retried = False

    def send(self, operation, *, timeout):
        while True:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Provider deadline reached")
            try:
                return operation(min(timeout, remaining))
            except OSError as error:
                delay = retry_delay(error)
                if self.retried or delay is None or self.deadline - time.monotonic() < delay + .5:
                    raise
                self.retried = True
                time.sleep(delay)
