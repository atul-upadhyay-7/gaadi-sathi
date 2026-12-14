"""Runtime configuration, read from the environment (and an optional .env file)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Gaadi Sathi"
    # Any Postgres URL works: local dev server, Neon, Supabase, Render.
    database_url: str = "postgresql+psycopg2://postgres@127.0.0.1:55432/gaadi_sathi"
    # A document expiring inside this window is reported as due_soon.
    due_soon_days: int = 30
    # How long an unconfirmed intake draft stays usable.
    draft_ttl_hours: int = 24
    # Days before expiry at which a nudge goes out, most distant first.
    reminder_stages: str = "30,7,1"
    timezone: str = "Asia/Kolkata"
    # Shared secret for the intake webhook. Empty closes the webhook: an event
    # that cannot be verified is never accepted, whatever it says.
    webhook_secret: str = ""
    # How far a signed timestamp may drift before the call is refused.
    webhook_tolerance_seconds: int = 300
    # Where a nudge actually goes: outbox (a file), ntfy (a free push topic), kipps.
    delivery_channel: str = "outbox"
    delivery_outbox_path: str = "var/outbox.jsonl"
    # How many times one reminder is tried before it is given up on.
    delivery_max_attempts: int = 3
    # First retry waits this long; each further retry doubles it.
    delivery_retry_base_minutes: int = 5
    ntfy_topic: str = ""
    ntfy_base_url: str = "https://ntfy.sh"

    @property
    def stages(self) -> tuple[int, ...]:
        """The cadence, parsed and ordered: 30, 7, 1."""
        values = [int(part) for part in self.reminder_stages.split(",") if part.strip()]
        return tuple(sorted(values, reverse=True))


@lru_cache
def get_settings() -> Settings:
    return Settings()
