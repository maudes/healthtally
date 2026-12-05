# User options chosen in the setup wizard and settings page.
# Stored in data/healthtally.config.json. Holds options only, no secrets:
# secrets (SMTP password, Redis token, SECRET_KEY) stay in .env.<ENV>.
import json
import os
import tempfile
from pathlib import Path
from typing import Literal, Optional

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    model_validator,
)

CONFIG_VERSION = 1
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "data" / "healthtally.config.json"
PATH_ENV_VAR = "HEALTHTALLY_CONFIG"


class ConfigError(Exception):
    """The settings file exists but cannot be used."""


class _Section(BaseModel):
    # A typo in the file should fail loudly, not be ignored
    model_config = ConfigDict(extra="forbid")


class LoginConfig(_Section):
    passphrase: bool = False
    email_otp: bool = True


class DataStorageConfig(_Section):
    # "env" keeps Phase 1 behaviour: use DATABASE_URL from .env.<ENV>
    engine: Literal["env", "sqlite", "sqlcipher"] = "env"
    path: str = "data/healthtally.db"


class EncryptionConfig(_Section):
    # True: the database file is encrypted with SQLCipher
    enabled: bool = False


class VaultConfig(_Section):
    """Passphrase login. Nothing here is secret: the data key is stored
    only in encrypted form, once per way of unlocking (passphrase, recovery
    key). Argon2id turns the passphrase into the key that unwraps it."""

    configured: bool = False
    kdf: Literal["argon2id"] = "argon2id"
    time_cost: int = Field(3, ge=1)
    memory_cost_kib: int = Field(65536, ge=8)
    parallelism: int = Field(4, ge=1)
    salt: Optional[str] = None
    wrapped_key: Optional[str] = None
    recovery_salt: Optional[str] = None
    recovery_wrapped_key: Optional[str] = None


class SecurityConfig(_Section):
    otp_ttl_minutes: int = Field(5, ge=1)
    otp_max_attempts: int = Field(3, ge=1)
    lock_minutes: int = Field(30, ge=1)
    # Wrong passphrases in a row before the lock
    passphrase_max_attempts: int = Field(5, ge=1)
    # Minutes without a request before the vault locks itself; 0 = never
    idle_lock_minutes: int = Field(15, ge=0)


class AppConfig(_Section):
    version: int = CONFIG_VERSION
    setup_completed: bool = False
    login: LoginConfig = LoginConfig()
    # "redis" keeps Phase 1 behaviour (Upstash)
    token_store: Literal["redis", "localkv"] = "redis"
    data_storage: DataStorageConfig = DataStorageConfig()
    encryption: EncryptionConfig = EncryptionConfig()
    vault: VaultConfig = VaultConfig()
    security: SecurityConfig = SecurityConfig()

    @model_validator(mode="after")
    def _encryption_needs_passphrase(self):
        # The database key is unlocked by the passphrase, so a vault that
        # encrypts its data cannot also turn passphrase login off
        if self.encryption.enabled and not self.login.passphrase:
            raise ValueError("Encryption needs passphrase login")
        return self

    @property
    def email_otp_login_allowed(self) -> bool:
        """Email OTP may sign in only if it is on and the data is not
        encrypted: an emailed code cannot unlock an encrypted database, and
        must not be a way around the passphrase."""
        return self.login.email_otp and not self.encryption.enabled


def config_path() -> Path:
    override = os.getenv(PATH_ENV_VAR)
    return Path(override) if override else DEFAULT_PATH


def load_config(path: Optional[Path] = None) -> AppConfig:
    """Read the settings file. A missing file means Phase 1 defaults."""
    path = Path(path) if path else config_path()
    if not path.exists():
        return AppConfig()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        # Never fall back to defaults here: that could silently switch a
        # local vault back to the cloud services
        raise ConfigError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(raw, dict) or raw.get("version") != CONFIG_VERSION:
        raise ConfigError(
            f"{path} has an unsupported version, expected {CONFIG_VERSION}"
        )
    try:
        return AppConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"{path} is not valid: {exc}") from exc


def save_config(config: AppConfig, path: Optional[Path] = None) -> Path:
    """Write the settings file atomically, readable by the owner only."""
    path = Path(path) if path else config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(config.model_dump(), indent=2) + "\n"

    # Write a temp file next to the target, then swap it in, so a crash
    # never leaves a half-written settings file
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return path


_cached: Optional[AppConfig] = None


def get_config() -> AppConfig:
    """Settings for the running app, read once and then cached."""
    global _cached
    if _cached is None:
        _cached = load_config()
    return _cached


def reload_config() -> AppConfig:
    """Drop the cache, for example after the settings page saved a change."""
    global _cached
    _cached = None
    return get_config()
