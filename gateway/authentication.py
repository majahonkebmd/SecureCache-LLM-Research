"""Local-development authentication: trust server configuration, never request labels."""
from collections.abc import Mapping
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re

import yaml

ROOT = Path(__file__).resolve().parents[1]
KEY_RE = re.compile(r"[A-Za-z0-9_-]{32,256}\Z")
ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")


class AuthenticationError(ValueError):
    pass


def validate_secret(value, name):
    if not isinstance(value, str) or not KEY_RE.fullmatch(value):
        raise ValueError(f"{name} must be a randomly generated URL-safe secret (32–256 characters)")
    return value


def configured_tenants(path=ROOT / "configs/tenants.yaml"):
    config = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    tenants = config["tenant_ids"]
    if (not isinstance(tenants, list) or not tenants
            or any(not isinstance(t, str) or not ID_RE.fullmatch(t) for t in tenants)
            or len(set(tenants)) != len(tenants)):
        raise ValueError("Invalid configured tenant IDs")
    return tuple(tenants)


def load_credentials(environ=None, path=ROOT / "configs/tenants.yaml"):
    environ = os.environ if environ is None else environ
    try:
        credentials = json.loads(environ.get("SECURECACHE_TENANT_KEYS", ""))
    except (ValueError, TypeError):
        raise ValueError("Set SECURECACHE_TENANT_KEYS to the private tenant-key JSON mapping") from None
    return validate_credentials(credentials, configured_tenants(path))


def validate_credentials(credentials, tenants):
    if not isinstance(credentials, Mapping) or set(credentials) != set(tenants):
        raise ValueError("Private credential map must contain exactly the configured tenants")
    values = [validate_secret(key, "Tenant key") for key in credentials.values()]
    if len(set(values)) != len(values):
        raise ValueError("Tenant credentials must be distinct")
    return dict(credentials)


class Authenticator:
    def __init__(self, credentials):
        # Keep only hashes in the authentication object; never log these or the original keys.
        self._digests = {tenant: sha256(key.encode("ascii")).digest()
                         for tenant, key in credentials.items()}

    def authenticate(self, authorization):
        scheme, sep, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not sep or not KEY_RE.fullmatch(token):
            raise AuthenticationError("Invalid or missing credentials")
        digest = sha256(token.encode("ascii")).digest()
        identity = None
        for tenant, expected in self._digests.items():
            if hmac.compare_digest(digest, expected):
                identity = tenant
        if identity is None:
            raise AuthenticationError("Invalid or missing credentials")
        return identity
