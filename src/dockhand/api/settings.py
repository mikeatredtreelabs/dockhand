"""The web app's settings, read from the environment (.env locally, the host's secrets
store when deployed). Tests replace them through FastAPI's dependency overrides."""

import os
from dataclasses import dataclass

# Local development values, like the other database users' (.env.example)
DEFAULT_AUTH_DATABASE_URL = "postgresql://dockhand_auth:dockhand_auth@localhost:5433/dockhand"
DEFAULT_WEB_DATABASE_URL = "postgresql://dockhand_web:dockhand_web@localhost:5433/dockhand"
DEFAULT_APPROVER_DATABASE_URL = (
    "postgresql://dockhand_approver:dockhand_approver@localhost:5433/dockhand"  # local only
)


@dataclass(frozen=True)
class Settings:
    auth_database_url: str  # the login desk: passwords and sessions (dockhand_auth)
    web_database_url: str  # the data desk: warehouse rows behind the tenant walls
    approver_database_url: str  # the decision desk: records approve or reject, nothing else
    # Send the session cookie only over HTTPS. On unless COOKIE_SECURE=false, which only
    # local development over plain http needs.
    secure_cookies: bool


def get_settings() -> Settings:
    return Settings(
        auth_database_url=os.environ.get("AUTH_DATABASE_URL", DEFAULT_AUTH_DATABASE_URL),
        web_database_url=os.environ.get("WEB_DATABASE_URL", DEFAULT_WEB_DATABASE_URL),
        approver_database_url=os.environ.get(
            "APPROVER_DATABASE_URL", DEFAULT_APPROVER_DATABASE_URL
        ),
        secure_cookies=os.environ.get("COOKIE_SECURE", "true").lower() != "false",
    )
