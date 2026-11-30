"""Lösenordshantering med scrypt (ingår i Pythons standardbibliotek)."""
import hashlib
import hmac
import secrets

_N, _R, _P = 2**14, 8, 1


def hasha_losenord(losenord: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(losenord.encode(), salt=salt, n=_N, r=_R, p=_P)
    return f"scrypt${_N}${_R}${_P}${salt.hex()}${h.hex()}"


def kontrollera_losenord(losenord: str, lagrad: str) -> bool:
    try:
        _, n, r, p, salt, h = lagrad.split("$")
        ny = hashlib.scrypt(
            losenord.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p)
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(ny.hex(), h)
