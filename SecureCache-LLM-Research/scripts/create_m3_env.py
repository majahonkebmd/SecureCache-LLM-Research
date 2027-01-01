"""Create a private operator-only shell environment; refuses to overwrite secrets."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shlex

from gateway.authentication import configured_tenants


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path(".env.m3"))
    args = parser.parse_args()
    values = {
        "SECURECACHE_TENANT_KEYS": json.dumps({t: secrets.token_urlsafe(32) for t in configured_tenants()}),
        "SECURECACHE_NAMESPACE_SECRET": secrets.token_urlsafe(32),
        "VLLM_API_KEY": secrets.token_urlsafe(32),
    }
    fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        for name, value in values.items():
            handle.write(f"export {name}={shlex.quote(value)}\n")
    print("Private environment created. Keep it on the trusted operator host.")


if __name__ == "__main__":
    main()
