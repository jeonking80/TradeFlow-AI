"""Mock ERP Admin Fault Injection endpoints and shared fault-trigger helper."""

from __future__ import annotations

import time
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth import verify_erp_api_key
from app.config import Settings, get_settings
from app.fault_injector import fault_injector
from app.schemas import (
    FaultInjectionRequest,
    FaultInjectionRuleState,
    FaultInjectionStatusResponse,
)

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(verify_erp_api_key)],
)

SUPPORTED_FAULT_ENDPOINTS: frozenset[str] = frozenset(
    {
        "POST /ERP/V1/PURCHASE-ORDERS",
        "POST /ERP/V1/INVENTORY/RESERVE",
    }
)


def normalize_fault_endpoint(raw: str) -> str:
    """Normalize a target endpoint string by collapsing spaces and uppercasing."""
    return " ".join(raw.strip().split()).upper()


def _require_simulation_enabled(settings: Settings) -> None:
    if not settings.erp_simulation_enabled:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "SIMULATION_DISABLED",
                "message": "Mock ERP fault injection simulation is disabled in this environment.",
            },
        )


def _serialize_rules() -> list[FaultInjectionRuleState]:
    return [
        FaultInjectionRuleState(
            target_endpoint=str(rule["target_endpoint"]),
            remaining_failures=int(rule["remaining_failures"]),
            status_code=int(rule["status_code"]),
            delay_seconds=float(rule["delay_seconds"]),
        )
        for rule in fault_injector.get_active_rules()
    ]


def maybe_trigger_simulated_fault(
    endpoint_key: str,
    simulate_header: str | None = None,
    *,
    settings: Settings | None = None,
) -> None:
    """Trigger a simulated HTTP 503/504 fault when ERP_SIMULATION_ENABLED is True."""
    cfg = settings or get_settings()
    if not cfg.erp_simulation_enabled:
        return

    parts = endpoint_key.strip().split(None, 1)
    if len(parts) == 2:
        method, path = parts[0], parts[1]
    else:
        method, path = "POST", endpoint_key.strip()

    fault = fault_injector.consume_fault(
        enabled=True,
        method=method,
        path=path,
        simulate_header=simulate_header,
    )
    if fault is None:
        return

    status_code, delay_seconds = fault
    if delay_seconds > 0:
        time.sleep(min(delay_seconds, 2.0))

    if status_code == status.HTTP_504_GATEWAY_TIMEOUT:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail={
                "code": "ERP_SIMULATED_TIMEOUT",
                "message": f"Simulated Mock ERP timeout on {endpoint_key}.",
                "details": {
                    "target_endpoint": endpoint_key,
                    "status_code": status_code,
                },
            },
        )

    raise HTTPException(
        status_code=status_code,
        detail={
            "code": "ERP_SIMULATED_UNAVAILABLE",
            "message": f"Simulated Mock ERP failure ({status_code}) on {endpoint_key}.",
            "details": {
                "target_endpoint": endpoint_key,
                "status_code": status_code,
            },
        },
    )


@router.get("/fault-injection", response_model=FaultInjectionStatusResponse)
def get_fault_injection_status(
    settings: Annotated[Settings, Depends(get_settings)],
) -> FaultInjectionStatusResponse:
    """Inspect active in-memory Mock ERP fault injection rules."""
    _require_simulation_enabled(settings)
    return FaultInjectionStatusResponse(
        simulation_enabled=True,
        rules=_serialize_rules(),
    )


@router.post("/fault-injection", response_model=FaultInjectionStatusResponse)
def configure_fault_injection(
    payload: FaultInjectionRequest,
    settings: Annotated[Settings, Depends(get_settings)],
) -> FaultInjectionStatusResponse:
    """Arm or clear a stateful in-memory fault injection rule (fail_next_n=0 clears)."""
    _require_simulation_enabled(settings)
    normalized_endpoint = normalize_fault_endpoint(payload.target_endpoint)
    if normalized_endpoint not in SUPPORTED_FAULT_ENDPOINTS:
        supported = sorted(SUPPORTED_FAULT_ENDPOINTS)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "UNSUPPORTED_FAULT_ENDPOINT",
                "message": (
                    f"Unsupported fault injection target endpoint '{normalized_endpoint}'. "
                    f"Supported endpoints: {', '.join(supported)}."
                ),
                "details": {
                    "target_endpoint": normalized_endpoint,
                    "supported_endpoints": supported,
                },
            },
        )
    fault_injector.configure(
        enabled=True,
        target_endpoint=normalized_endpoint,
        fail_next_n=payload.fail_next_n,
        status_code=payload.status_code,
        delay_seconds=payload.delay_seconds,
    )
    return FaultInjectionStatusResponse(
        simulation_enabled=True,
        rules=_serialize_rules(),
    )
