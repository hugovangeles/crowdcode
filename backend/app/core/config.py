from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = ROOT_DIR / "data"
DEV_SECRET = "crowdcode-dev-secret-change-in-production-32bytes"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ROOT_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "CrowdCode"
    app_env: str = "development"
    api_v1_prefix: str = "/api/v1"
    secret_key: str = DEV_SECRET
    access_token_expire_minutes: int = 60 * 24

    database_url: str = f"sqlite:///{DEFAULT_DATA_DIR / 'crowdcode.db'}"
    redis_url: str = "redis://localhost:6379/0"

    # AI Provider defaults
    # Reasoning provider for new projects. "auto" = use opencode's default `model` when opencode is set up on
    # this machine, otherwise the offline local analyzer. local_dev | auto | opencode | openai | anthropic | gemini
    default_llm_provider: str = "auto"
    # Coding agent for new projects: local_workspace_agent | opencode | claude_code | openai_codex | gemini_cli
    default_coding_agent: str = "local_workspace_agent"
    openai_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-opus-5-5"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    # opencode compatibility: read the same layered config (system/IT > project > user) for providers,
    # policies and agents. Empty dirs mean the OS defaults; tests and containers point them elsewhere.
    opencode_compat_enabled: bool = True
    opencode_system_dir: str = ""  # default: /Library/Application Support/opencode (macOS) or /etc/opencode
    opencode_global_dir: str = ""  # default: ~/.config/opencode
    opencode_managed_plist: str = ""  # default: /Library/Managed Preferences/ai.opencode.managed.plist (macOS MDM)
    # Organisation config published at <url>/.well-known/opencode. Like opencode, CrowdCode reads the URLs the
    # user logged in to (`opencode auth login <url>` -> "wellknown" entries in auth.json) and loads their config as
    # the lowest layer. Extra URLs (comma separated) are for hosts where nobody ran `opencode auth login`.
    opencode_wellknown_enabled: bool = True
    opencode_auth_file: str = ""  # default: $XDG_DATA_HOME/opencode/auth.json or ~/.local/share/opencode/auth.json
    opencode_wellknown_urls: str = ""
    opencode_wellknown_timeout_seconds: float = 5.0

    # Git / Managed Repositories
    managed_repos_dir: str = str(DEFAULT_DATA_DIR / "managed_repos")
    worktrees_dir: str = str(DEFAULT_DATA_DIR / "worktrees")
    github_token: str = ""
    github_webhook_secret: str = ""

    # CORS
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Rate limits
    rate_limit_requests_per_minute: int = 120

    # Execution engine
    execution_worker_enabled: bool = True  # background worker that drains the execution queue
    worker_poll_seconds: float = 3.0
    stale_task_seconds: int = 900  # active tasks without a heartbeat for this long are recovered
    agent_timeout_seconds: int = 900
    validation_timeout_seconds: int = 300
    # Command templates for external coding agent CLIs; {prompt} is substituted as one argv item.
    claude_code_command: str = "claude -p {prompt} --permission-mode acceptEdits --output-format json"
    codex_command: str = "codex exec --full-auto {prompt}"
    gemini_cli_command: str = "gemini --approval-mode auto_edit -p {prompt}"
    # opencode picks the model, provider and gateway from its own config (incl. the company well-known config);
    # add `-m provider/model` to pin one.
    opencode_command: str = "opencode run {prompt}"

    # Development-only switches (always off when APP_ENV=production)
    allow_fault_injection: bool = True  # lets demos/tests force a failing validation run
    allow_local_git_remotes: bool = True  # lets a local path be used as a git remote

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    if settings.is_production:
        if settings.secret_key == DEV_SECRET or len(settings.secret_key) < 32:
            raise RuntimeError("SECRET_KEY must be set to a random value of at least 32 characters in production")
        settings.allow_fault_injection = False
        settings.allow_local_git_remotes = False
    DEFAULT_DATA_DIR.mkdir(parents=True, exist_ok=True)
    Path(settings.managed_repos_dir).mkdir(parents=True, exist_ok=True)
    Path(settings.worktrees_dir).mkdir(parents=True, exist_ok=True)
    return settings
