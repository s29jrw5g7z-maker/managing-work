"""Private key handling, isolated in one place. The key is read once from the
SOLANA_PRIVATE_KEY environment variable, never written to a log, a DB row, or
stdout, and never accepted as a CLI argument (which would land in shell
history). If it's not set, every live-signing path refuses and the bot stays
in paper mode."""
from __future__ import annotations

from solders.keypair import Keypair
from solders.message import to_bytes_versioned
from solders.signature import Signature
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
    keypair, and returns the serialized signed transaction bytes. Only this
    wallet's signature slot is filled; any other signer slots (for example a
    gasless swap where Jupiter pays the fee) are kept as they came. The key
    never leaves this process."""
    kp = _load_keypair()
    tx = VersionedTransaction.from_bytes(unsigned_tx_bytes)
    message = tx.message
    n = message.header.num_required_signatures
    signers = list(message.account_keys)[:n]
    if kp.pubkey() not in signers:
        raise RuntimeError("transaction does not ask for this wallet's signature")
    sigs = list(tx.signatures) + [Signature.default()] * max(0, n - len(tx.signatures))
    sigs[signers.index(kp.pubkey())] = kp.sign_message(to_bytes_versioned(message))
    return bytes(VersionedTransaction.populate(message, sigs[:n]))


def sign_close_accounts(accounts: list[tuple[str, str]], blockhash: str) -> bytes:
    """Builds and signs one transaction that closes empty token accounts of
    this wallet, sending their rent back to it. `accounts` holds
    (token account, token program) pairs. CloseAccount is instruction 9 in
    both SPL Token and Token-2022; the program itself refuses a non-empty
    account, so tokens can never be burned this way."""
    from solders.hash import Hash
    from solders.instruction import AccountMeta, Instruction
    from solders.message import MessageV0
    from solders.pubkey import Pubkey

    kp = _load_keypair()
    me = kp.pubkey()
    ixs = [Instruction(Pubkey.from_string(program), bytes([9]), [
        AccountMeta(Pubkey.from_string(account), is_signer=False, is_writable=True),
        AccountMeta(me, is_signer=False, is_writable=True),
        AccountMeta(me, is_signer=True, is_writable=False),
    ]) for account, program in accounts]
    message = MessageV0.try_compile(me, ixs, [], Hash.from_string(blockhash))
    return bytes(VersionedTransaction(message, [kp]))


def sign_burn_and_close(accounts: list[tuple[str, str, str, int]], blockhash: str) -> bytes:
    """Builds and signs one transaction that burns every token in the given
    accounts and then closes them, sending their rent back to this wallet.
    `accounts` holds (token account, mint, token program, raw amount). Burn is
    instruction 8 and CloseAccount 9 in both SPL Token and Token-2022. Only for
    worthless spam tokens the user named; see reclaim.BURN_MINTS."""
    from solders.hash import Hash
    from solders.instruction import AccountMeta, Instruction
    from solders.message import MessageV0
    from solders.pubkey import Pubkey

    kp = _load_keypair()
    me = kp.pubkey()
    ixs = []
    for account, mint, program, amount in accounts:
        prog, acc = Pubkey.from_string(program), Pubkey.from_string(account)
        ixs.append(Instruction(prog, bytes([8]) + int(amount).to_bytes(8, "little"), [
            AccountMeta(acc, is_signer=False, is_writable=True),
            AccountMeta(Pubkey.from_string(mint), is_signer=False, is_writable=True),
            AccountMeta(me, is_signer=True, is_writable=False),
        ]))
        ixs.append(Instruction(prog, bytes([9]), [
            AccountMeta(acc, is_signer=False, is_writable=True),
            AccountMeta(me, is_signer=False, is_writable=True),
            AccountMeta(me, is_signer=True, is_writable=False),
        ]))
    message = MessageV0.try_compile(me, ixs, [], Hash.from_string(blockhash))
    return bytes(VersionedTransaction(message, [kp]))
