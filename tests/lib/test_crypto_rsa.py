"""The drive's RSA key from the QR text."""

from __future__ import annotations

import pytest
from cryptography.hazmat.primitives.asymmetric import dsa, padding, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from custom_components.hoermann_ble.hoermann_lib.crypto_rsa import load_device_public_key, rsa_pkcs1v15_encrypt
from custom_components.hoermann_ble.hoermann_lib.protocol import QrFormatError


def _der(key: rsa.RSAPrivateKey | dsa.DSAPrivateKey) -> bytes:
    return key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)


def test_load_and_encrypt_roundtrip() -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    plaintext = b"root-key-bytes-32-long-padding!!"
    ciphertext = rsa_pkcs1v15_encrypt(load_device_public_key(_der(key)), plaintext)
    assert ciphertext != plaintext
    assert key.decrypt(ciphertext, padding.PKCS1v15()) == plaintext


def test_garbage_is_a_qr_error() -> None:
    with pytest.raises(QrFormatError):
        load_device_public_key(b"\x30\x82\x01\x00" + bytes(256))


def test_other_key_type_is_a_qr_error() -> None:
    with pytest.raises(QrFormatError):
        load_device_public_key(_der(dsa.generate_private_key(key_size=2048)))
