"""Pembaca matriks RBAC SSOT §11.3."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class RbacMatrix:
    """Resource -> action -> himpunan peran yang diizinkan."""

    roles: frozenset[str]
    resources: Mapping[str, Mapping[str, frozenset[str]]]

    def can(self, roles: Iterable[str], resource: str, action: str) -> bool:
        """True bila salah satu peran memiliki aksi pada resource."""

        allowed = self.resources.get(resource, {}).get(action, frozenset())
        return any(str(role) in allowed for role in roles)

    def roles_for(self, resource: str, action: str) -> frozenset[str]:
        """Daftar peran yang boleh melakukan resource/action."""

        return self.resources.get(resource, {}).get(action, frozenset())


def _validate(data: Any, path: Path) -> RbacMatrix:
    if not isinstance(data, dict):
        raise ValueError(f"RBAC harus berupa object: {path}")
    roles = frozenset(str(role) for role in data.get("roles", []))
    raw_resources = data.get("resources")
    if not isinstance(raw_resources, dict):
        raise ValueError(f"RBAC resources tidak valid: {path}")
    resources: dict[str, dict[str, frozenset[str]]] = {}
    for resource, actions in raw_resources.items():
        if not isinstance(actions, dict):
            raise ValueError(f"RBAC actions tidak valid untuk {resource}")
        parsed: dict[str, frozenset[str]] = {}
        for action, allowed_roles in actions.items():
            allowed = frozenset(str(role) for role in allowed_roles)
            unknown = allowed - roles
            if unknown:
                raise ValueError(f"Peran tidak dikenal di RBAC {resource}.{action}: {unknown}")
            parsed[action] = allowed
        resources[str(resource)] = parsed
    return RbacMatrix(roles=roles, resources=resources)


@lru_cache
def load_rbac(path: str | Path | None = None) -> RbacMatrix:
    """Baca RBAC sekali per proses."""

    target = Path(path) if path else Path(__file__).with_name("rbac.yaml")
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    return _validate(data, target)
