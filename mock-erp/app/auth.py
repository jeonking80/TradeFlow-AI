import hmac
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status

from app.config import Settings, get_settings


def verify_erp_api_key(
    settings: Annotated[Settings, Depends(get_settings)],
    x_erp_api_key: Annotated[str | None, Header(alias="X-ERP-API-Key")] = None,
) -> str:
    """Validate X-ERP-API-Key header with constant-time comparison."""
    if not x_erp_api_key or not hmac.compare_digest(
        x_erp_api_key.encode("utf-8"),
        settings.ERP_API_KEY.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "INVALID_ERP_API_KEY",
                "message": "Invalid or missing X-ERP-API-Key header.",
            },
        )
    return x_erp_api_key
