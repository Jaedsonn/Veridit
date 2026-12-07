"""Cifra do segredo TOTP em repouso com Fernet (AES-128-CBC + HMAC-SHA256) e MFA_ENCRYPTION_KEY"""

from cryptography.fernet import Fernet


class FernetSecretCipher:
    def __init__(self, key: bytes) -> None:
        self._fernet = Fernet(key)

    def encrypt(self, plaintext: bytes) -> bytes:
        return self._fernet.encrypt(plaintext)

    def decrypt(self, ciphertext: bytes) -> bytes:
        return self._fernet.decrypt(ciphertext)
