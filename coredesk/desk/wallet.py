"""Private key handling, isolated in one place. The key is read once from the
SOLANA_PRIVATE_KEY environment variable, never written to a log, a DB row, or
stdout, and never accepted as a CLI argument (which would land in shell
history). If it's not set, every live-signing path refuses and the bot stays
in paper mode."""
from __future__ import annotations

from solders.keypair import Keypair
from solders.transaction import VersionedTransaction

from .config import CONFIG


class WalletNotConfigured(RuntimeError):
    pass


def _load_keypair() -> Keypair:
    if not CONFIG.solana_private_key:
        raise WalletNotConfigured(
            "SOLANA_PRIVATE_KEY is not set. Paper mode only. "
            "Never paste a private key into chat or a commit -- set it as an "
            "environment variable on the machine that runs this bot."
        )
    return Keypair.from_base58_string(CONFIG.solana_private_key)


def public_key() -> str:
    return str(_load_keypair().pubkey())


def sign_versioned_tx(unsigned_tx_bytes: bytes) -> bytes:
    """Deserializes an unsigned VersionedTransaction, signs it with the local
    keypair, and returns the serialized signed transaction bytes. The key
    never leaves this process."""
    kp = _load_keypair()
    tx = VersionedTransaction.from_bytes(unsigned_tx_bytes)
    message = tx.message
    signed = VersionedTransaction(message, [kp])
    return bytes(signed)
