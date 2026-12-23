"""Cifrado en reposo AES-256-GCM para PHI, blind index y hashing scrypt clínico."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_TOKEN_PREFIX = "v1:"
_NONCE_SIZE = 12
_KEY_SIZE = 32
_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def generate_phi_key() -> str:
    """Genera una llave aleatoria de 256 bits en base64url para CARDIOASIST_PHI_KEY."""
    return base64.urlsafe_b64encode(os.urandom(_KEY_SIZE)).decode("ascii")


def _decode_key(raw: str) -> bytes:
    cleaned = raw.strip()
    if not cleaned:
        raise ValueError("Llave PHI vacía.")
    padding = "=" * (-len(cleaned) % 4)
    try:
        key = base64.urlsafe_b64decode((cleaned + padding).encode("ascii"))
    except Exception as exc:
        raise ValueError("CARDIOASIST_PHI_KEY no es base64url válido.") from exc
    if len(key) != _KEY_SIZE:
        raise ValueError(f"CARDIOASIST_PHI_KEY debe decodificar exactamente {_KEY_SIZE} bytes.")
    return key


def normalize_mrn(value: str | None) -> str:
    """Normaliza el n.º de historia clínica para el blind index (sin espacios ni guiones)."""
    if not value:
        return ""
    return re.sub(r"[\s\-_/\.]+", "", value.strip().upper())


class PhiCipher:
    """Cifrador AES-256-GCM con AAD ligada a (case_code, field_name) y rotación v1."""

    def __init__(self, primary_key_b64: str, legacy_keys_b64: str = "") -> None:
        self._primary_key = _decode_key(primary_key_b64)
        self._primary_aes = AESGCM(self._primary_key)
        self._legacy_aes: list[AESGCM] = []
        for item in (legacy_keys_b64 or "").split(","):
            item = item.strip()
            if item:
                self._legacy_aes.append(AESGCM(_decode_key(item)))
        self._blind_subkey = hashlib.sha256(b"phi-blind-idx:" + self._primary_key).digest()

    @staticmethod
    def _build_aad(case_code: str, field_name: str) -> bytes:
        return f"{case_code.strip()}:{field_name.strip()}".encode()

    def encrypt_field(
        self,
        plaintext: str | None,
        *,
        case_code: str,
        field_name: str,
    ) -> str | None:
        if plaintext is None:
            return None
        cleaned = str(plaintext).strip()
        if cleaned == "":
            return None
        nonce = os.urandom(_NONCE_SIZE)
        aad = self._build_aad(case_code, field_name)
        ct = self._primary_aes.encrypt(nonce, cleaned.encode("utf-8"), aad)
        return _TOKEN_PREFIX + base64.urlsafe_b64encode(nonce + ct).decode("ascii")

    def decrypt_field(
        self,
        token: str | None,
        *,
        case_code: str,
        field_name: str,
    ) -> str | None:
        if token is None:
            return None
        raw_token = str(token).strip()
        if raw_token == "":
            return None
        if not raw_token.startswith(_TOKEN_PREFIX):
            raise ValueError("Formato de token PHI no soportado.")
        b64_part = raw_token[len(_TOKEN_PREFIX) :]
        padding = "=" * (-len(b64_part) % 4)
        blob = base64.urlsafe_b64decode((b64_part + padding).encode("ascii"))
        if len(blob) <= _NONCE_SIZE + 16:
            raise ValueError("Token PHI corrupto o truncado.")
        nonce = blob[:_NONCE_SIZE]
        ct = blob[_NONCE_SIZE:]
        aad = self._build_aad(case_code, field_name)

        for cipher in (self._primary_aes, *self._legacy_aes):
            try:
                pt = cipher.decrypt(nonce, ct, aad)
                return pt.decode("utf-8")
            except InvalidTag:
                continue
        raise ValueError("No se pudo descifrar el campo PHI (llave o AAD inválida).")

    def blind_index(self, value: str | None) -> str | None:
        norm = normalize_mrn(value)
        if not norm:
            return None
        return hmac.new(self._blind_subkey, norm.encode("utf-8"), hashlib.sha256).hexdigest()


def hash_clinical_password(password: str) -> str:
    """Hashea contraseña clínica con hashlib.scrypt (Python stdlib, sin dependencias extra)."""
    if not password or len(password) < 8:
        raise ValueError("La contraseña debe tener al menos 8 caracteres.")
    salt = os.urandom(16)
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    salt_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    dk_b64 = base64.urlsafe_b64encode(dk).decode("ascii")
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${salt_b64}${dk_b64}"


def verify_clinical_password(password: str, stored_hash: str | None) -> bool:
    """Verifica contraseña clínica en tiempo constante contra hash scrypt."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.strip().split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n = int(parts[1])
        r = int(parts[2])
        p = int(parts[3])
        salt = base64.urlsafe_b64decode((parts[4] + "=" * (-len(parts[4]) % 4)).encode("ascii"))
        expected_dk = base64.urlsafe_b64decode(
            (parts[5] + "=" * (-len(parts[5]) % 4)).encode("ascii")
        )
    except Exception:
        return False
    if n < 1024 or r < 1 or p < 1 or len(salt) < 8 or len(expected_dk) < 16:
        return False
    dk = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=len(expected_dk),
    )
    return hmac.compare_digest(dk, expected_dk)
