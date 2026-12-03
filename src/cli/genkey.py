"""Generate random secrets for local development.

    python -m cli.genkey            # one APP_MASTER_KEY (JWT + storage keys are derived from it)
    python -m cli.genkey --explicit # separate JWT_SIGNING_KEY and STORAGE_FERNET_KEY

Values are printed to the terminal only. Put them in .env (git-ignored) or a secrets manager.
Never paste them into chat, tickets or commits.
"""

from __future__ import annotations

import argparse
import secrets

from cryptography.fernet import Fernet


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="genkey", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--explicit", action="store_true", help="print JWT_SIGNING_KEY and STORAGE_FERNET_KEY instead")
    args = parser.parse_args(argv)
    if args.explicit:
        print(f"JWT_SIGNING_KEY={secrets.token_urlsafe(48)}")
        print(f"STORAGE_FERNET_KEY={Fernet.generate_key().decode()}")
    else:
        print(f"APP_MASTER_KEY={secrets.token_urlsafe(48)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
