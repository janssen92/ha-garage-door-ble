"""
RSA part of the registration, deliberately kept separate from protocol.py:
this keeps protocol.py 100% free of third-party dependencies, while this
module encapsulates the one spot that needs a crypto library.

Corresponds to HAL.Android.RSA.RSAEngine.Encrypt(data, fOAEP: false), i.e.
RSAES-PKCS1-v1_5 (no OAEP!). For a port to C/C++, the equivalent mbedTLS
function would be `mbedtls_rsa_pkcs1_encrypt` with MBEDTLS_RSA_PKCS_V15.
"""

from __future__ import annotations

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_der_public_key

from .protocol import QrFormatError


def load_device_public_key(der_bytes: bytes) -> RSAPublicKey:
    """The drive's RSA key from the QR text; QrFormatError if it isn't one."""
    try:
        key = load_der_public_key(der_bytes, backend=default_backend())
    except (ValueError, UnsupportedAlgorithm) as exc:
        raise QrFormatError("The QR text holds no readable key.") from exc
    if not isinstance(key, RSAPublicKey):
        raise QrFormatError("The QR text holds no RSA key.")
    return key


def rsa_pkcs1v15_encrypt(pubkey: RSAPublicKey, data: bytes) -> bytes:
    # The drive only decrypts PKCS#1 v1.5 (see the module docstring); OAEP is not an option.
    return pubkey.encrypt(data, padding.PKCS1v15())  # NOSONAR: PKCS#1 v1.5 is required by the drive
