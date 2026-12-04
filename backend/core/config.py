from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    environment: str
    cors_allowed_origins: tuple[str, ...]
    owner_session_ttl_hours: int
    owner_cookie_secure: bool
    owner_session_cookie_name: str
    owner_csrf_cookie_name: str
    max_request_bytes: int = 65536

    @classmethod
    def from_environment(cls) -> Settings:
        environment = os.getenv("APP_ENV", "development").strip().lower()
        if environment not in {"development", "test", "production"}:
            raise ValueError("APP_ENV must be development, test, or production.")

        origins = tuple(
            origin.strip().rstrip("/")
            for origin in os.getenv(
                "CORS_ALLOWED_ORIGINS", "http://localhost:5173"
            ).split(",")
            if origin.strip()
        )
        if not origins or "*" in origins:
            raise ValueError("Configure explicit CORS_ALLOWED_ORIGINS; wildcard origins are not allowed.")

        ttl_hours = int(os.getenv("OWNER_SESSION_TTL_HOURS", "8"))
        if not 1 <= ttl_hours <= 24:
            raise ValueError("OWNER_SESSION_TTL_HOURS must be between 1 and 24.")

        cookie_secure_value = os.getenv(
            "OWNER_COOKIE_SECURE", "true" if environment == "production" else "false"
        ).lower()
        if cookie_secure_value not in {"true", "false"}:
            raise ValueError("OWNER_COOKIE_SECURE must be true or false.")
        if environment == "production" and cookie_secure_value != "true":
            raise ValueError("OWNER_COOKIE_SECURE must be true in production.")

        return cls(
            environment=environment,
            cors_allowed_origins=origins,
            owner_session_ttl_hours=ttl_hours,
            owner_cookie_secure=cookie_secure_value == "true",
            owner_session_cookie_name=os.getenv(
                "OWNER_SESSION_COOKIE_NAME", "voltcare_owner_session"
            ),
            owner_csrf_cookie_name=os.getenv(
                "OWNER_CSRF_COOKIE_NAME", "voltcare_owner_csrf"
            ),
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_environment()
