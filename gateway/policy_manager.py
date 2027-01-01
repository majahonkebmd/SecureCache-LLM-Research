"""Immutable per-process cache policy; namespaces are never selected by clients."""
from dataclasses import dataclass
from hashlib import sha256
import hmac

from gateway.authentication import validate_secret

POLICIES = ("A", "B", "C")


def backend_mode(policy):
    if policy not in POLICIES:
        raise ValueError("Cache policy must be A, B or C")
    return "off" if policy == "A" else "on"


@dataclass(frozen=True, repr=False)
class PolicyManager:
    policy: str
    namespace_secret: str

    def __post_init__(self):
        backend_mode(self.policy)
        validate_secret(self.namespace_secret, "Namespace secret")

    def salt(self, tenant_id):
        if not tenant_id:
            raise ValueError("Authenticated tenant identity required")
        # B retains the exact M2 global, unsalted namespace. A is disabled at startup.
        if self.policy in ("A", "B"):
            return None
        return hmac.new(self.namespace_secret.encode("ascii"),
                        b"SecureCache-LLM:C:v1\x00" + tenant_id.encode("ascii"),
                        sha256).hexdigest()
