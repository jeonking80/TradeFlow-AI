from dataclasses import dataclass
from threading import Lock


@dataclass
class FaultRule:
    """In-memory fault simulation rule for resilience testing (STEP 8)."""

    target_endpoint: str
    remaining_failures: int
    status_code: int = 503
    delay_seconds: float = 0.0


class FaultInjector:
    """Thread-safe in-memory fault injection state respecting ERP_SIMULATION_ENABLED."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._rules: dict[str, FaultRule] = {}

    def configure(
        self,
        *,
        enabled: bool,
        target_endpoint: str,
        fail_next_n: int,
        status_code: int = 503,
        delay_seconds: float = 0.0,
    ) -> FaultRule | None:
        if not enabled:
            return None
        key = " ".join(target_endpoint.strip().split()).upper()
        with self._lock:
            if fail_next_n <= 0:
                self._rules.pop(key, None)
                return None
            rule = FaultRule(
                target_endpoint=key,
                remaining_failures=fail_next_n,
                status_code=status_code,
                delay_seconds=delay_seconds,
            )
            self._rules[key] = rule
            return rule

    def consume_fault(
        self,
        *,
        enabled: bool,
        method: str,
        path: str,
        simulate_header: str | None = None,
    ) -> tuple[int, float] | None:
        """Return (status_code, delay_seconds) if a simulated fault should fire."""
        if not enabled:
            return None

        if simulate_header:
            normalized = simulate_header.strip().lower()
            if normalized == "503":
                return (503, 0.0)
            if normalized == "timeout":
                return (504, 3.0)

        key = " ".join(f"{method} {path}".strip().split()).upper()
        with self._lock:
            rule = self._rules.get(key)
            if rule is None or rule.remaining_failures <= 0:
                return None
            rule.remaining_failures -= 1
            status_code = rule.status_code
            delay_seconds = rule.delay_seconds
            if rule.remaining_failures <= 0:
                self._rules.pop(key, None)
            return (status_code, delay_seconds)

    def get_active_rules(self) -> list[dict[str, object]]:
        with self._lock:
            return [
                {
                    "target_endpoint": rule.target_endpoint,
                    "remaining_failures": rule.remaining_failures,
                    "status_code": rule.status_code,
                    "delay_seconds": rule.delay_seconds,
                }
                for rule in self._rules.values()
            ]

    def reset(self) -> None:
        with self._lock:
            self._rules.clear()


fault_injector = FaultInjector()
