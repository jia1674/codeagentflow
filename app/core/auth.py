"""API Key authentication dependency for FastAPI endpoints.

Validates the X-API-Key header against the configured API_KEY.
In development mode without a configured key, authentication is bypassed
with a warning. In production mode, a valid API key is always required.
"""

from __future__ import annotations

import logging
from typing import Optional

from fastapi import Depends, Request
from fastapi.security import APIKeyHeader

from app.core.config import get_settings
from app.core.exceptions import AuthError

logger = logging.getLogger(__name__)

API_KEY_HEADER = APIKeyHeader(name="X-API-Key", auto_error=False)


def _get_api_key_dependency(require_auth: bool = True):
    """Factory that creates an API key validation dependency.

    Args:
        require_auth: If True, missing/invalid keys return 401.
                      If False, authentication is advisory (logged but not enforced).
    """

    async def verify_api_key(
        request: Request,
        api_key_header: Optional[str] = Depends(API_KEY_HEADER),
    ) -> bool:  # always returns True on success; raises AuthError on failure
        settings = get_settings()

        # No API key configured — bypass auth in dev, block in prod
        if not settings.api_key:
            if settings.app_env == "production":
                logger.critical("API_KEY not configured in production — blocking all requests")
                raise AuthError("Service misconfigured — no API key set in production")
            return True

        # API key configured — validate
        if api_key_header and api_key_header == settings.api_key:
            return True

        if require_auth:
            logger.warning(
                f"Authentication failed from {request.client.host if request.client else 'unknown'}"
            )
            raise AuthError("Invalid or missing API key. Provide a valid key in the X-API-Key header.")

        return True

    return verify_api_key


# Public dependency — use in route Depends()
require_api_key = _get_api_key_dependency(require_auth=True)
