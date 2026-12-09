"""Application settings, loaded from the environment or the repo-root .env."""

from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_repo_root() -> Path:
    """Locate the repository root by searching upward for a marker file.

    Counting `.parents[N]` is fragile, because the layout differs by environment:
    in the repository this file sits at `apps/api/src/sendox_api/config.py`, but
    the container image flattens it to `/app/src/sendox_api/config.py`. An index
    that is correct for one raises IndexError on the other — which is exactly how
    the container's migrations broke once the index was "fixed" for the repo.

    `docker-compose.yml` is the marker because it is committed, so a fresh clone
    has it, unlike `.env`.
    """
    here = Path(__file__).resolve()
    for candidate in here.parents:
        if (candidate / "docker-compose.yml").is_file():
            return candidate
    # Container image: the repository is not present and configuration arrives
    # through the environment, so point somewhere harmless that has no .env.
    return here.parent


_REPO_ROOT = _find_repo_root()

# RFC 7518 section 3.2: an HS256 key must be at least as long as the hash output.
MIN_JWT_SECRET_BYTES = 32


class Settings(BaseSettings):
    """Every tunable the API reads. Defaults match docker-compose.yml."""

    model_config = SettingsConfigDict(
        env_file=(_REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    env: str = "development"
    log_level: str = "INFO"

    # Backing services
    database_url: str = "postgresql+psycopg://sendox:sendox@localhost:5432/sendox"
    # The URL the application serves requests on, when it should differ from
    # the one above.
    #
    # `database_url` has to be privileged: Alembic creates roles and policies,
    # and `pg_dump` needs to read past row-level security. Railway's provided
    # URL is the `postgres` superuser, for whom RLS is skipped entirely — so
    # until this is set, isolation rests on every session helper remembering
    # to `SET LOCAL ROLE sendox_app`, which `RESET ROLE` can undo from inside
    # a transaction.
    #
    # Point this at `sendox_app` in production. Unset, it falls back to
    # `database_url` so one URL still runs a laptop and the test suite.
    app_database_url: str | None = None
    redis_url: str = "redis://localhost:6379/0"
    chroma_url: str = "http://localhost:8001"
    mjml_url: str = "http://localhost:7070"

    # The non-superuser role every application session switches into, so that
    # row-level security actually applies. Created by the initial migration.
    db_app_role: str = "sendox_app"

    # HTTP
    cors_origins: str = "http://localhost:3000"
    web_base_url: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8000"

    # "Continue with Google". The OAuth client id from Google Cloud, which is
    # public (the browser needs it too); empty means the button is not offered.
    google_client_id: str = ""

    # Auth. The default is long enough to satisfy HS256's 32-byte minimum and
    # obviously unusable in production, where `_reject_weak_secrets` refuses it.
    jwt_secret: str = "dev-only-insecure-secret-change-me-before-deploying"

    # Master secret for credential encryption. Per-tenant keys are derived from
    # it, so this is the only value to rotate — but rotating it makes every
    # stored Shopify token unreadable, requiring a reconnect.
    encryption_key: str = "dev-only-insecure-encryption-key-change-me-too"
    session_cookie_name: str = "sendox_session"

    # Mail. Defaults point at Mailpit in docker-compose; phase 1.10 swaps the host
    # for Amazon SES, which also speaks SMTP, so nothing else changes here.
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_use_tls: bool = False
    # Must be on a domain verified in SES, which `.local` can never be. The
    # old default silently guaranteed every transactional email was rejected
    # the moment this stopped going to a local Mailpit.
    mail_from: str = "Sendox <no-reply@sendox.online>"

    # AWS and SES (phase 1.10). Credentials are read from the environment
    # rather than the ambient boto3 chain on purpose: a worker that silently
    # picks up a developer's personal `~/.aws/credentials` is a worker that
    # sends a brand's email from the wrong account, and the failure is
    # invisible until somebody reads the headers.
    aws_region: str = "ap-southeast-2"
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None
    # SES routes opens, clicks, bounces and complaints through a configuration
    # set. Without one, nothing downstream of a send is observable.
    ses_configuration_set: str | None = None

    # Where uploaded library images are written. Local disk, because the API
    # runs on one machine and object storage is a dependency this does not
    # need yet. The column that references them holds a URL, so moving to S3
    # later changes this setting and nothing else.
    library_dir: str = "var/library"
    # Images we derive rather than fetch: a hero with a gradient burned into
    # it, because the original had nowhere white type could go.
    assets_dir: str = "var/assets"
    # Where the seeded reference designs live. They ship with the web app and
    # are served by it, so they are not in `library_dir`, which only holds
    # what an operator uploaded. The composer has to read both or it shows
    # the design agent a moodboard with most of the pictures missing.
    library_seed_dir: str = "../web/public/library"

    # Platform administration. Comma-separated email addresses that may see
    # the operator dashboard — every workspace on the installation, and the
    # shared template library.
    #
    # An environment variable rather than a column on `users`, for three
    # reasons. There is no bootstrap problem: the first admin exists the
    # moment the variable is set, with no chicken-and-egg about who grants it.
    # There is nothing to escalate to: an attacker with write access to the
    # database cannot make themselves an operator, because the list is not in
    # the database. And revoking is a deploy rather than a migration, which at
    # this size is the faster of the two.
    #
    # It would be the wrong choice for a product with many operators who come
    # and go. This has one.
    platform_admins: str = ""

    # Tracking (M17). Opens and clicks are measured by our own endpoints
    # rather than SES event publishing: SES reports an open for the account,
    # not for the subscriber, and the product needs to say which contact
    # clicked which link.
    tracking_enabled: bool = True
    # Origin the pixel and click links point at. Must be publicly reachable
    # from a mail client, which `api_base_url` is not in development — an
    # untunnelled localhost simply records nothing, which is the right
    # failure for a dev machine.
    #
    # Deliberately separate so it can later be a CNAME on the merchant's own
    # sending domain. A link whose host does not match the From domain is a
    # mild spam signal and looks like a redirector to anyone who hovers it;
    # aligning them is R2 work, and this is the setting it will use.
    tracking_base_url: str | None = None

    # Hard ceiling on one dispatch, independent of the SES quota. The quota
    # protects Amazon; this protects the merchant from a mistake in an audience
    # filter, and it is deliberately low until there is a campaign engine with
    # an audience preview in front of it (M13).
    max_recipients_per_run: int = 500

    # Shopify (phase 1.2)
    shopify_api_key: str | None = None
    shopify_api_secret: str | None = None
    # Must stay identical to [access_scopes] in shopify.app.toml. Shopify
    # compares the scopes we ask for against the ones the app declares, so a
    # drift here is not a smaller request — it is a failed or silently
    # downgraded install. This default was missing read_checkouts while the
    # manifest had it; only a .env override was keeping the two in step, which
    # means any deployment without that variable would have broken OAuth.
    shopify_scopes: str = "read_customers,read_orders,read_products,read_checkouts"
    shopify_api_version: str = "2026-10"
    # Public HTTPS origin Shopify redirects back to. Must match a redirect URL
    # registered on the app, and cannot be localhost.
    public_base_url: str | None = None
    shopify_dev_store: str | None = None
    # Development only: dev storefronts are password-protected, and the crawler
    # cannot read a brand's voice through a login wall. Never set in production,
    # where merchant storefronts are public by definition.
    shopify_storefront_password: str | None = None

    # AI (wired up in phase 0.5)
    anthropic_api_key: str | None = None
    anthropic_model: str = "claude-sonnet-5"
    # Cataloguing a photograph is not a reasoning task — "what is this of,
    # and what does it feel like" — and a workspace has a couple of hundred
    # of them. The small model costs roughly a tenth as much and is as good
    # at this, so it is used wherever the job is description rather than
    # judgement.
    anthropic_small_model: str = "claude-haiku-4-5-20251001"
    # The creative step gets `anthropic_model`; everything that checks,
    # compares or tags gets this one. The split is deliberate and it is about
    # where the money should go rather than about saving money: designing the
    # email and writing it is the product, and a factual audit against a
    # catalogue row or a tag on a library entry is not.
    #
    # Measured over the December evaluation, moving the claim checker and the
    # design critic here cuts about an eighth off the cost of an email while
    # the creative step keeps the best model available.
    anthropic_check_model: str = "claude-sonnet-5"
    # Spending. All three are off in production, where a merchant's build is
    # always a real, fresh model call.
    #
    # `llm_cache` keeps every reply under the hash of the model and the whole
    # prompt, and answers an identical question from the table instead of the
    # API. On for tests and evaluation runs, where the same brief is built
    # again and again and only the stage that changed should cost anything.
    llm_cache: bool = False
    # The same cache, for a workspace being shown to an audience: a brief that
    # was built in rehearsal replays at once and for nothing. A rebuild still
    # asks the model.
    demo_mode: bool = False
    # Send through the Message Batches API: half price, answered in minutes
    # rather than seconds. Evaluation runs only — nobody waits at a screen
    # for a batch.
    llm_batch: bool = False
    # Only needed for an API key that is not scoped to a workspace
    # (sk-ant-usr-...). Console-issued keys carry their own workspace.
    anthropic_workspace_id: str | None = None
    embedding_model: str = "BAAI/bge-small-en-v1.5"

    # Observability
    sentry_dsn: str | None = None

    # Nightly `pg_dump` to S3. A separate key from the SES one on purpose:
    # the sending key can send mail as the brand, this one can write to one
    # bucket, and one key with both permissions is one leak with both.
    backup_s3_bucket: str | None = None
    backup_s3_prefix: str = "pg/"
    backup_aws_access_key_id: str | None = None
    backup_aws_secret_access_key: str | None = None
    # Which database the dump reads. Defaults to the application's own URL,
    # which works on Railway because that user is the superuser and therefore
    # bypasses row-level security.
    #
    # It is overridable because the application role must not be: `sendox_app`
    # has neither SUPERUSER nor BYPASSRLS, so `pg_dump` as that role aborts
    # with "query would be affected by row-level security policy" and produces
    # nothing. Point this at a read-only BYPASSRLS role when the app stops
    # connecting as a superuser.
    backup_database_url: str | None = None
    # S3 lifecycle expires objects too; this is the belt to that's braces,
    # and it is what makes the retention visible in our own logs.
    backup_retention_days: int = 7

    # Email images and brand logos. A third key, separate again from SES and
    # from backups: this one writes world-readable brand images, and it must
    # not be able to send mail or delete a backup.
    #
    # Unset means local disk, which is how a laptop runs the stack without an
    # AWS account. On Railway it must be set — a service filesystem there is
    # ephemeral, so a derived image written to disk is gone on the next deploy
    # while the URL to it is already inside sent email.
    assets_s3_bucket: str | None = None
    assets_s3_region: str = "ap-southeast-2"
    assets_aws_access_key_id: str | None = None
    assets_aws_secret_access_key: str | None = None
    # The origin serving those objects. Separate from bucket and region so a
    # CDN can be put in front later by changing one variable, rather than
    # rewriting URLs that are already in recipients' inboxes.
    assets_public_base_url: str | None = None

    @model_validator(mode="after")
    def _reject_weak_secrets(self) -> "Settings":
        """Refuse to start a production app with a weak or default signing key.

        HS256 needs at least 32 bytes of key material; anything shorter weakens
        every session token the platform issues. Failing at startup is far better
        than discovering it from a forged token later.
        """
        if not self.is_production:
            return self

        if self.encryption_key.startswith("dev-only"):
            raise ValueError(
                "ENCRYPTION_KEY is still the development default. "
                "Generate one with: openssl rand -base64 48"
            )
        if self.jwt_secret.startswith("dev-only"):
            raise ValueError(
                "JWT_SECRET is still the development default. "
                "Generate one with: openssl rand -base64 48"
            )
        if len(self.jwt_secret.encode()) < MIN_JWT_SECRET_BYTES:
            raise ValueError(
                f"JWT_SECRET must be at least {MIN_JWT_SECRET_BYTES} bytes for HS256; "
                f"got {len(self.jwt_secret.encode())}. "
                "Generate one with: openssl rand -base64 48"
            )
        return self

    @property
    def shopify_configured(self) -> bool:
        return bool(self.shopify_api_key and self.shopify_api_secret)

    @property
    def shopify_scope_list(self) -> list[str]:
        return [scope.strip() for scope in self.shopify_scopes.split(",") if scope.strip()]

    @property
    def oauth_redirect_uri(self) -> str:
        """Where Shopify sends the merchant back after they approve.

        Falls back to the local API so the app still boots without a tunnel; the
        OAuth flow itself refuses to start without a public URL.
        """
        base = (self.public_base_url or self.api_base_url).rstrip("/")
        return f"{base}/shopify/callback"

    @property
    def platform_admin_emails(self) -> set[str]:
        """Lower-cased, so a capital letter in a login does not lock someone out."""
        return {email.strip().lower() for email in self.platform_admins.split(",") if email.strip()}

    @property
    def tracking_origin(self) -> str:
        """Where tracking links point. Public if anything here is."""
        base = self.tracking_base_url or self.public_base_url or self.api_base_url
        return base.rstrip("/")

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.env.lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    """Cached so settings are parsed once per process."""
    return Settings()
