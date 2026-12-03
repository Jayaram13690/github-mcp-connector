"""Validated configuration. Fails closed: bad or weak config stops startup."""

from __future__ import annotations

from urllib.parse import urlparse

from cryptography.fernet import Fernet
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from config.secrets import (
    MIN_MASTER_KEY_CHARS,
    derived_fernet_key,
    derived_jwt_signing_key,
    normalize_pem,
    parse_rsa_private_key,
    read_private_key_file,
)
from config.toolsets import Toolset

_MIN_SECRET_LEN = 32
_PLACEHOLDER_PREFIXES = ("replace-", "your-", "changeme")


class ConfigError(RuntimeError):
    """Raised when configuration is missing or unsafe."""


class ClientRegistration(BaseModel):
    """A pre-registered public OAuth client (PKCE required, no secret)."""

    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(min_length=1, max_length=256)
    redirect_uris: list[str] = Field(min_length=1)

    @field_validator("redirect_uris")
    @classmethod
    def _safe_uris(cls, uris: list[str]) -> list[str]:
        for uri in uris:
            if "#" in uri or not uri.startswith(("https://", "http://localhost", "http://127.0.0.1")):
                raise ValueError(f"unsafe redirect uri: {uri!r}")
        return uris


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    environment: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"
    public_base_url: str

    github_app_client_id: str = Field(min_length=1)
    github_app_client_secret: SecretStr
    jwt_signing_key: SecretStr
    storage_fernet_key: SecretStr
    redis_url: SecretStr | None = None

    allowed_origins: list[str] = Field(default_factory=list)
    mcp_oauth_clients: list[ClientRegistration] = Field(default_factory=list)

    github_api_version: str = "2022-11-28"
    github_api_base_url: str = "https://api.github.com"
    github_timeout_seconds: float = Field(default=10.0, gt=0, le=60)
    github_max_retries: int = Field(default=2, ge=0, le=5)
    max_response_chars: int = Field(default=60_000, ge=1_000, le=1_000_000)
    max_page_size: int = Field(default=50, ge=1, le=100)
    tenant_id: str = "default"
    # Opt-in: log method, path, status and required-permission header of every GitHub call (no tokens or bodies).
    log_github_calls: bool = False
    # Tools never exercised against real GitHub (fork_repository, create_repository) stay unregistered unless this is on.
    enable_unverified_tools: bool = False

    enable_context: bool = True
    enable_repos: bool = True
    enable_git: bool = True
    enable_issues: bool = True
    enable_pull_requests: bool = True
    enable_actions: bool = True
    # Write and destructive toolsets are OFF by default (plan section 6).
    enable_repos_write: bool = False
    enable_issues_write: bool = False
    enable_pull_requests_write: bool = False
    enable_actions_write: bool = False
    enable_repos_destructive: bool = False
    enable_pull_requests_destructive: bool = False

    # Machine identity (Phase 4)
    enable_machine_auth: bool = False
    github_app_id: str | None = None
    # Provide the App private key ONE way: a file path (preferred: mount it from a secrets manager)
    # or the PEM itself in the environment. Setting both is an error.
    github_app_private_key_file: str | None = None
    github_app_private_key: SecretStr | None = None
    # Optional single master secret. When set, JWT_SIGNING_KEY and STORAGE_FERNET_KEY are derived
    # from it with HKDF unless given explicitly. Explicit values always win.
    app_master_key: SecretStr | None = None
    machine_store_dir: str | None = None  # file store for the machine registry when no Redis
    machine_token_ttl_seconds: int = Field(default=900, ge=60, le=3600)

    # Write safety
    idempotency_ttl_seconds: int = Field(default=86_400, ge=60)
    approval_ttl_seconds: int = Field(default=300, ge=30, le=3600)
    # Glob patterns of branches the connector must never write to (commits, deletes, new refs).
    # Default protects main/master. An empty list "[]" turns the guard off explicitly.
    protected_branches: list[str] = Field(default_factory=lambda: ["main", "master"])
    max_file_bytes: int = Field(default=1_000_000, ge=1_000, le=10_000_000)

    @field_validator("protected_branches")
    @classmethod
    def _clean_patterns(cls, patterns: list[str]) -> list[str]:
        if any(not p.strip() for p in patterns):
            raise ValueError("protected branch patterns must not be blank")
        return [p.strip() for p in patterns]

    @model_validator(mode="before")
    @classmethod
    def _derive_keys_from_master(cls, data: object) -> object:
        """Fill JWT_SIGNING_KEY / STORAGE_FERNET_KEY from APP_MASTER_KEY when they are not set."""
        if not isinstance(data, dict):
            return data
        master = data.get("app_master_key") or data.get("APP_MASTER_KEY")
        if isinstance(master, SecretStr):
            master = master.get_secret_value()
        if not isinstance(master, str) or not master.strip():
            return data
        if len(master) < MIN_MASTER_KEY_CHARS or master.lower().startswith(_PLACEHOLDER_PREFIXES):
            raise ValueError(
                f"APP_MASTER_KEY must be a real random value of at least {MIN_MASTER_KEY_CHARS} characters"
            )
        derived = dict(data)
        if not (data.get("jwt_signing_key") or data.get("JWT_SIGNING_KEY")):
            derived["jwt_signing_key"] = derived_jwt_signing_key(master)
        if not (data.get("storage_fernet_key") or data.get("STORAGE_FERNET_KEY")):
            derived["storage_fernet_key"] = derived_fernet_key(master)
        return derived

    @field_validator(
        "redis_url",
        "github_app_private_key",
        "github_app_private_key_file",
        "github_app_id",
        "machine_store_dir",
        "app_master_key",
        mode="before",
    )
    @classmethod
    def _empty_redis_is_none(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("github_app_client_id", "github_app_client_secret", "jwt_signing_key", mode="after")
    @classmethod
    def _no_placeholders(cls, value: str | SecretStr) -> str | SecretStr:
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        if not raw.strip():
            raise ValueError("must not be empty")
        if raw.lower().startswith(_PLACEHOLDER_PREFIXES):
            raise ValueError("looks like an unreplaced placeholder from .env.example")
        return value

    @field_validator("github_app_private_key", mode="after")
    @classmethod
    def _normalize_private_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        pem = normalize_pem(value.get_secret_value())  # env files hold the PEM on one line with literal "\n"
        try:
            parse_rsa_private_key(pem)
        except ValueError as exc:
            raise ValueError(f"GITHUB_APP_PRIVATE_KEY is {exc}") from None
        return SecretStr(pem)

    @field_validator("public_base_url")
    @classmethod
    def _normalize_base_url(cls, value: str) -> str:
        parsed = urlparse(value)
        if any(marker in value.lower() for marker in ("replace", "your-", "example.invalid")):
            raise ValueError("PUBLIC_BASE_URL still contains a placeholder")
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("PUBLIC_BASE_URL must be an absolute http(s) URL")
        if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
            raise ValueError("PUBLIC_BASE_URL must be an origin without path, query or fragment")
        return value.rstrip("/")

    @field_validator("storage_fernet_key")
    @classmethod
    def _valid_fernet(cls, value: SecretStr) -> SecretStr:
        try:
            Fernet(value.get_secret_value().encode())
        except (ValueError, TypeError) as exc:
            raise ValueError("STORAGE_FERNET_KEY is not a valid Fernet key") from exc
        return value

    @field_validator("jwt_signing_key")
    @classmethod
    def _strong_jwt_key(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < _MIN_SECRET_LEN:
            raise ValueError(f"JWT_SIGNING_KEY must be at least {_MIN_SECRET_LEN} characters")
        return value

    @model_validator(mode="after")
    def _load_private_key_file(self) -> Settings:
        if self.github_app_private_key_file is None:
            return self
        if self.github_app_private_key is not None:
            raise ValueError("set GITHUB_APP_PRIVATE_KEY_FILE or GITHUB_APP_PRIVATE_KEY, not both")
        try:
            pem = read_private_key_file(self.github_app_private_key_file)
        except (ValueError, OSError) as exc:
            raise ValueError(str(exc)) from None
        self.github_app_private_key = SecretStr(pem)
        return self

    @model_validator(mode="after")
    def _production_guards(self) -> Settings:
        if self.environment.lower() == "production":
            if urlparse(self.public_base_url).scheme != "https":
                raise ValueError("PUBLIC_BASE_URL must be https in production")
            if self.redis_url is None:
                raise ValueError("REDIS_URL is required in production (shared auth state)")
        if self.enable_machine_auth:
            if not self.github_app_id or self.github_app_private_key is None:
                raise ValueError(
                    "ENABLE_MACHINE_AUTH requires GITHUB_APP_ID and GITHUB_APP_PRIVATE_KEY_FILE "
                    "(or GITHUB_APP_PRIVATE_KEY)"
                )
            if self.redis_url is None and not self.machine_store_dir:
                raise ValueError("ENABLE_MACHINE_AUTH requires REDIS_URL (or MACHINE_STORE_DIR for development)")
            if self.is_production and self.redis_url is None:
                raise ValueError("machine identity needs Redis in production")
        return self

    # -- derived values ---------------------------------------------------
    @property
    def resource_url(self) -> str:
        """Canonical protected-resource URL; must equal what hosts connect to."""
        return f"{self.public_base_url}/mcp"

    @property
    def allowed_hosts(self) -> list[str]:
        # Public host plus loopback (container/orchestrator health probes). A DNS-rebinding
        # attacker's Host header is their own domain, never a loopback name.
        return [urlparse(self.public_base_url).netloc, "localhost:*", "127.0.0.1:*", "localhost", "127.0.0.1"]

    @property
    def trusted_origins(self) -> list[str]:
        """Browser origins allowed to call us: our own (the consent page POSTs from it) plus ALLOWED_ORIGINS."""
        return list(dict.fromkeys([self.public_base_url, *self.allowed_origins]))

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    def toolset_enabled(self, toolset: Toolset) -> bool:
        return bool(getattr(self, f"enable_{toolset.value}"))

    @property
    def enabled_toolsets(self) -> frozenset[Toolset]:
        return frozenset(t for t in Toolset if self.toolset_enabled(t))


def load_settings(**overrides: object) -> Settings:
    """Load settings, converting validation errors into a secret-free ConfigError."""
    try:
        return Settings(**overrides)  # type: ignore[arg-type]
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise ConfigError(f"invalid configuration: {problems}") from None
