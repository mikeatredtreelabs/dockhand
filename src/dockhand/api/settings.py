"""The web app's settings, read from the environment (.env locally, the host's secrets
store when deployed). Tests replace them through FastAPI's dependency overrides."""

import os
from dataclasses import dataclass, field

# Local development values, like the other database users' (.env.example)
DEFAULT_AUTH_DATABASE_URL = "postgresql://dockhand_auth:dockhand_auth@localhost:5433/dockhand"
DEFAULT_WEB_DATABASE_URL = "postgresql://dockhand_web:dockhand_web@localhost:5433/dockhand"
DEFAULT_APPROVER_DATABASE_URL = (
    "postgresql://dockhand_approver:dockhand_approver@localhost:5433/dockhand"  # local only
)
DEFAULT_ADMIN_DATABASE_URL = (
    "postgresql://dockhand_admin:dockhand_admin@localhost:5433/dockhand"  # local only
)
DEFAULT_PUBLIC_DATABASE_URL = (
    "postgresql://dockhand_public:dockhand_public@localhost:5433/dockhand"  # local only
)
DEFAULT_PORTAL_DATABASE_URL = (
    "postgresql://dockhand_portal:dockhand_portal@localhost:5433/dockhand"  # local only
)

LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")
DEFAULT_MCP_URL = "http://localhost:8000/mcp"
DEFAULT_WEB_URL = "http://localhost:3000"
# The repository the software factory page shows (decision 0040)
DEFAULT_FACTORY_REPO = "mikeatredtreelabs/dockhand"


@dataclass(frozen=True)
class Settings:
    auth_database_url: str  # the login desk: passwords and sessions (dockhand_auth)
    web_database_url: str  # the data desk: warehouse rows behind the tenant walls
    approver_database_url: str  # the decision desk: records approve or reject, nothing else
    # Send the session cookie only over HTTPS. On unless COOKIE_SECURE=false, which only
    # local development over plain http needs.
    secure_cookies: bool
    # The question desk: adds a brand user's question for that brand, nothing else
    portal_database_url: str = DEFAULT_PORTAL_DATABASE_URL
    # The admin desk: changes the signed-in admin's own 3PL's users and settings
    admin_database_url: str = DEFAULT_ADMIN_DATABASE_URL
    # The public request desk: adds a "request a demo" form, nothing else
    public_database_url: str = DEFAULT_PUBLIC_DATABASE_URL
    # The public live demo (decision 0026): visitors enter with one click and can look at
    # everything, but every request that would change something is refused. Off unless
    # DEMO_MODE=true; only the hosted demo turns it on.
    demo_mode: bool = False
    # The host names the MCP server answers to at /mcp (decision 0030). Local only unless
    # MCP_ALLOWED_HOSTS (comma-separated) says otherwise.
    mcp_allowed_hosts: tuple[str, ...] = LOCAL_HOSTS
    # The MCP server's address as an assistant reaches it, shown on the Tokens page so a
    # person can copy the command that connects Claude Code. Set with MCP_URL.
    mcp_url: str = DEFAULT_MCP_URL
    # The website's address, where OAuth sends a person to sign in and click Allow
    # (/connect, decision 0031). Set with WEB_URL.
    web_url: str = DEFAULT_WEB_URL
    # The software factory page (decision 0040): the public repository it reads, and an
    # optional GitHub token that can only read public repositories (raises GitHub's limit
    # from 60 to 5,000 requests an hour). Set with FACTORY_REPO and GITHUB_READ_TOKEN; the
    # token is left out of the settings' printed form.
    factory_repo: str = DEFAULT_FACTORY_REPO
    github_read_token: str | None = field(default=None, repr=False)

    @property
    def oauth_issuer(self) -> str:
        """The OAuth authorization server's address: the MCP server's site, without a path
        ("http://localhost:8000"). Its /authorize, /token, /register and /revoke are there."""
        scheme, _, rest = self.mcp_url.partition("://")
        return f"{scheme}://{rest.split('/', 1)[0]}"


def get_settings() -> Settings:
    return Settings(
        auth_database_url=os.environ.get("AUTH_DATABASE_URL", DEFAULT_AUTH_DATABASE_URL),
        web_database_url=os.environ.get("WEB_DATABASE_URL", DEFAULT_WEB_DATABASE_URL),
        approver_database_url=os.environ.get(
            "APPROVER_DATABASE_URL", DEFAULT_APPROVER_DATABASE_URL
        ),
        secure_cookies=os.environ.get("COOKIE_SECURE", "true").lower() != "false",
        portal_database_url=os.environ.get("PORTAL_DATABASE_URL", DEFAULT_PORTAL_DATABASE_URL),
        admin_database_url=os.environ.get("ADMIN_DATABASE_URL", DEFAULT_ADMIN_DATABASE_URL),
        public_database_url=os.environ.get(
            "REQUEST_DESK_DATABASE_URL", DEFAULT_PUBLIC_DATABASE_URL
        ),
        demo_mode=os.environ.get("DEMO_MODE", "false").lower() == "true",
        mcp_allowed_hosts=tuple(
            h.strip()
            for h in os.environ.get("MCP_ALLOWED_HOSTS", ",".join(LOCAL_HOSTS)).split(",")
            if h.strip()
        ),
        mcp_url=os.environ.get("MCP_URL", DEFAULT_MCP_URL),
        web_url=os.environ.get("WEB_URL", DEFAULT_WEB_URL).rstrip("/"),
        factory_repo=os.environ.get("FACTORY_REPO", DEFAULT_FACTORY_REPO),
        github_read_token=os.environ.get("GITHUB_READ_TOKEN") or None,
    )
