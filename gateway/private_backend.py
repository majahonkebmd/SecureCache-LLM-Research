"""The backend is reachable only through an operator-owned private Unix socket."""
import os
from pathlib import Path
import stat

import httpx

BACKEND = "http://127.0.0.1:8000"  # HTTP origin only; transport connects via Unix socket.


def socket_path(environ=None):
    environ = os.environ if environ is None else environ
    raw = environ.get("SECURECACHE_SOCKET", "")
    path = Path(raw)
    if not raw or not path.is_absolute() or len(os.fsencode(raw)) >= 104:
        raise ValueError("Set SECURECACHE_SOCKET to a short absolute path in a private directory")
    parent = path.parent
    # Use mktemp -d (0700); do not permit symlinked or group/world accessible parents.
    if parent.resolve() != parent or parent.stat().st_uid != os.getuid():
        raise ValueError("Socket directory must be owned by the operator and not symlinked")
    if stat.S_IMODE(parent.stat().st_mode) != 0o700:
        raise ValueError("Socket directory must have permissions 0700")
    if path.is_symlink():
        raise ValueError("Socket path cannot be a symlink")
    return path


def backend_transport():
    return httpx.AsyncHTTPTransport(uds=str(socket_path()), trust_env=False,
                                    limits=httpx.Limits(max_connections=32, max_keepalive_connections=16))
