#!/usr/bin/env python3
"""Polymarket credentials from environment only. No secrets in this repo.

Set in .env (never commit it):
  POLYMARKET_PRIVATE_KEY   signer private key (0x...)
  POLYMARKET_FUNDER        deposit/proxy wallet address that holds funds
  POLYMARKET_SIGNATURE_TYPE  3 for deposit wallet (default), 1/2 legacy proxy
Optional CLOB API creds (derived automatically if omitted):
  POLYMARKET_API_KEY / POLYMARKET_API_SECRET / POLYMARKET_API_PASSPHRASE
"""
import os

def _load_dotenv():
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, ".env"), os.path.join(os.getcwd(), ".env")):
        try:
            for line in open(path, encoding="utf-8"):
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        except Exception:
            pass

_load_dotenv()

def load(path=None):
    """Return creds dict from env. `path` is a legacy arg, ignored on purpose:
    credentials must never be read from a file inside the repo tree."""
    _load_dotenv()
    creds = {
        "PRIVATE_KEY": os.environ.get("POLYMARKET_PRIVATE_KEY", ""),
        "FUNDER": os.environ.get("POLYMARKET_FUNDER") or os.environ.get("POLYMARKET_WALLET", ""),
        "SIGNATURE_TYPE": os.environ.get("POLYMARKET_SIGNATURE_TYPE", "3"),
        "API_KEY": os.environ.get("POLYMARKET_API_KEY", ""),
        "API_SECRET": os.environ.get("POLYMARKET_API_SECRET", ""),
        "API_PASSPHRASE": os.environ.get("POLYMARKET_API_PASSPHRASE", ""),
    }
    if not creds["PRIVATE_KEY"]:
        raise RuntimeError(
            "POLYMARKET_PRIVATE_KEY not set. Copy .env.example to .env and fill it in. "
            "Live is enabled by default, so without keys the trader fails safe "
            "and places no orders. Paper mode (live_enabled=false, paper=true) "
            "needs no keys at all.")
    return creds

def make_client(creds):
    """Return (py_clob_client_v2 client, creds). Used for balance reads."""
    from py_clob_client_v2 import ClobClient
    from py_clob_client_v2.clob_types import ApiCreds
    client = ClobClient(
        host="https://clob.polymarket.com", chain_id=137,
        key=creds["PRIVATE_KEY"],
        signature_type=int(float(creds.get("SIGNATURE_TYPE") or 3)),
        funder=creds.get("FUNDER") or None)
    if creds.get("API_KEY"):
        client.set_api_creds(ApiCreds(
            api_key=creds["API_KEY"], api_secret=creds["API_SECRET"],
            api_passphrase=creds["API_PASSPHRASE"]))
    else:
        client.set_api_creds(client.create_or_derive_api_creds())
    return client, creds

def make_secure_client(creds):
    """polymarket-client SecureClient (live market orders)."""
    from polymarket import SecureClient
    return SecureClient.create(
        private_key=creds["PRIVATE_KEY"], wallet=creds.get("FUNDER") or None)
