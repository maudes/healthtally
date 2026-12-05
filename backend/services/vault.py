# Passphrase vault: one random data key, stored wrapped (encrypted) twice,
# once under the passphrase and once under a recovery key.
#   passphrase --Argon2id--> key-encrypting key --AES-GCM--> data key
# The data key is what SQLCipher uses. Changing the passphrase only
# re-wraps it, so the database is never re-encrypted. A wrong passphrase
# fails the AES-GCM tag check, so no separate "password hash" is needed.
import base64
import secrets
import unicodedata
from typing import Optional

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from backend.config.app_config import VaultConfig

MIN_PASSPHRASE_LENGTH = 10
_AAD_PASSPHRASE = b"healthtally-vault-v1:passphrase"
_AAD_RECOVERY = b"healthtally-vault-v1:recovery"


class WrongSecret(Exception):
    """The passphrase or recovery key does not unlock the vault."""


class WeakPassphrase(ValueError):
    pass


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def normalize_passphrase(passphrase: str) -> bytes:
    # NFKC so the same text typed on another keyboard or OS still matches
    return unicodedata.normalize("NFKC", passphrase).encode("utf-8")


def normalize_recovery_key(recovery_key: str) -> bytes:
    return "".join(recovery_key.split()).replace("-", "").upper().encode()


def check_passphrase(passphrase: str) -> None:
    if len(unicodedata.normalize("NFKC", passphrase)) < MIN_PASSPHRASE_LENGTH:
        raise WeakPassphrase(
            f"Use at least {MIN_PASSPHRASE_LENGTH} characters."
        )


def new_recovery_key() -> str:
    """160 random bits as 8 groups of 4 letters/digits, e.g. ABCD-2345-..."""
    raw = base64.b32encode(secrets.token_bytes(20)).decode()
    return "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))


def _derive(secret: bytes, salt: bytes, vault: VaultConfig) -> bytes:
    return hash_secret_raw(
        secret=secret,
        salt=salt,
        time_cost=vault.time_cost,
        memory_cost=vault.memory_cost_kib,
        parallelism=vault.parallelism,
        hash_len=32,
        type=Type.ID,
    )


def _wrap(data_key: bytes, secret: bytes, salt: bytes, aad: bytes,
          vault: VaultConfig) -> str:
    nonce = secrets.token_bytes(12)
    sealed = AESGCM(_derive(secret, salt, vault)).encrypt(nonce, data_key, aad)
    return _b64(nonce + sealed)


def _unwrap(wrapped: str, secret: bytes, salt: str, aad: bytes,
            vault: VaultConfig) -> bytes:
    raw = _unb64(wrapped)
    kek = _derive(secret, _unb64(salt), vault)
    try:
        return AESGCM(kek).decrypt(raw[:12], raw[12:], aad)
    except InvalidTag as exc:
        raise WrongSecret("Wrong passphrase or recovery key") from exc


def create_vault(
    passphrase: str, params: Optional[VaultConfig] = None
) -> tuple[VaultConfig, str, bytes]:
    """Return (vault settings, recovery key to show once, data key)."""
    check_passphrase(passphrase)
    base = params or VaultConfig()
    data_key = secrets.token_bytes(32)
    recovery_key = new_recovery_key()
    salt, recovery_salt = secrets.token_bytes(16), secrets.token_bytes(16)
    vault = base.model_copy(update={
        "configured": True,
        "salt": _b64(salt),
        "recovery_salt": _b64(recovery_salt),
        "wrapped_key": _wrap(
            data_key, normalize_passphrase(passphrase), salt,
            _AAD_PASSPHRASE, base),
        "recovery_wrapped_key": _wrap(
            data_key, normalize_recovery_key(recovery_key), recovery_salt,
            _AAD_RECOVERY, base),
    })
    return vault, recovery_key, data_key


def unlock_with_passphrase(vault: VaultConfig, passphrase: str) -> bytes:
    if not vault.configured:
        raise WrongSecret("No passphrase is set")
    return _unwrap(vault.wrapped_key, normalize_passphrase(passphrase),
                   vault.salt, _AAD_PASSPHRASE, vault)


def unlock_with_recovery(vault: VaultConfig, recovery_key: str) -> bytes:
    if not vault.configured:
        raise WrongSecret("No passphrase is set")
    return _unwrap(vault.recovery_wrapped_key,
                   normalize_recovery_key(recovery_key),
                   vault.recovery_salt, _AAD_RECOVERY, vault)


def rewrap_passphrase(
    vault: VaultConfig, data_key: bytes, new_passphrase: str
) -> VaultConfig:
    """Same data key under a new passphrase and a fresh salt."""
    check_passphrase(new_passphrase)
    salt = secrets.token_bytes(16)
    return vault.model_copy(update={
        "salt": _b64(salt),
        "wrapped_key": _wrap(
            data_key, normalize_passphrase(new_passphrase), salt,
            _AAD_PASSPHRASE, vault),
    })
