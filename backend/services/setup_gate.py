# One-time setup code, shown only in the server console (like a Jupyter
# token). Whoever can read the console owns the machine, so a web client
# that can reach the API still cannot run the wizard without it.
import base64
import hashlib
import hmac
import secrets
from typing import Callable, Optional

MAX_FAILURES = 5


def _show(message: str) -> None:
    # flush: with output redirected to a log, a buffered code would not
    # appear until much later
    print(message, flush=True)


def _digest(code: str) -> bytes:
    return hashlib.sha256(_normalize(code).encode()).digest()


def _normalize(code: str) -> str:
    return "".join(code.split()).replace("-", "").upper()


class SetupGate:
    def __init__(
        self,
        announce: Callable[[str], None] = _show,
        max_failures: int = MAX_FAILURES,
    ) -> None:
        self._announce = announce
        self._max_failures = max_failures
        self._digest: Optional[bytes] = None
        self._failures = 0

    @property
    def is_open(self) -> bool:
        return self._digest is not None

    def issue(self) -> str:
        """Create a fresh code and show it in the console. The old one
        stops working."""
        raw = base64.b32encode(secrets.token_bytes(10)).decode()  # 16 chars
        code = "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))
        self._digest = _digest(code)
        self._failures = 0
        self._announce(
            f"HealthTally setup code: {code}\n"
            "Enter it in the setup wizard. It works once."
        )
        return code

    def verify(self, code: str) -> bool:
        if self._digest is None:
            return False
        if hmac.compare_digest(_digest(code), self._digest):
            return True
        self._failures += 1
        if self._failures >= self._max_failures:
            # Guessing is over: the old code dies, a new one appears in the
            # console where only the machine owner can read it
            self.issue()
        return False

    def close(self) -> None:
        self._digest = None
        self._failures = 0


setup_gate = SetupGate()
