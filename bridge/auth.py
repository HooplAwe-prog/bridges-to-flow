"""PIN hashing for per-user sign-in (v1.0).

Secrets format (App settings -> Secrets on Streamlit Cloud, or
.streamlit/secrets.toml locally; never commit it):

    DEMO_MODE = "false"

    [USERS.recruiter1]
    role = "recruiter"
    pin_hash = "pbkdf2_sha256$200000$<salt hex>$<hash hex>"

Make a hash with:  python -m bridge.auth
Use non-identifying user names (recruiter1, manager1, admin1): failed sign-ins
are logged by user name.
"""

from __future__ import annotations

import getpass
import hashlib
import hmac
import secrets

from .config import PIN_HASH_ITERATIONS

ALGO = "pbkdf2_sha256"


def hash_pin(pin: str, iterations: int = PIN_HASH_ITERATIONS, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, iterations)
    return f"{ALGO}${iterations}${salt.hex()}${dk.hex()}"


def verify_pin(pin: str, stored: str) -> bool:
    """Constant-time check of a PIN against a stored hash. Malformed hashes never match."""
    try:
        algo, iters, salt_hex, hash_hex = stored.split("$")
        if algo != ALGO:
            return False
        dk = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt_hex), int(iters))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except (ValueError, AttributeError):
        return False


if __name__ == "__main__":
    p1 = getpass.getpass("New PIN (6+ digits): ")
    p2 = getpass.getpass("Repeat PIN: ")
    if p1 != p2 or len(p1) < 6:
        raise SystemExit("PINs did not match or were shorter than 6 characters.")
    print(hash_pin(p1))
