"""Collibra REST 2.0 client used by the seed and export scripts.

Auth: basic auth. The password is read, in order, from
  1. env COLLIBRA_PASSWORD
  2. macOS Keychain item  (security find-generic-password -a <user> -s <keychain_service> -w)
It is never written to disk or logged.

Operating-model IDs (asset/attribute/relation/domain types, roles, statuses) are resolved
BY NAME at runtime, because every Collibra tenant's operating model differs.
"""
from __future__ import annotations

import base64
import functools
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterable

PAGE = 1000


class CollibraError(RuntimeError):
    pass


def _password(user: str, keychain_service: str) -> str:
    if os.environ.get("COLLIBRA_PASSWORD"):
        return os.environ["COLLIBRA_PASSWORD"]
    out = subprocess.run(
        ["security", "find-generic-password", "-a", user, "-s", keychain_service, "-w"],
        capture_output=True, text=True,
    )
    if out.returncode != 0 or not out.stdout.strip():
        raise CollibraError(
            f"No Collibra password: set COLLIBRA_PASSWORD or run "
            f"`security add-generic-password -U -a {user} -s {keychain_service} -w`"
        )
    return out.stdout.rstrip("\n")


class Collibra:
    def __init__(self, base_url: str, user: str, keychain_service: str = "collibra-snowflake"):
        self.base = base_url.rstrip("/") + "/rest/2.0"
        token = base64.b64encode(f"{user}:{_password(user, keychain_service)}".encode()).decode()
        self._headers = {"Authorization": f"Basic {token}", "Accept": "application/json",
                         "Content-Type": "application/json"}

    # ------------------------------------------------------------------ http
    def request(self, method: str, path: str, body: Any = None, params: dict | None = None) -> Any:
        url = self.base + path
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, headers=self._headers, method=method)
        try:
            with urllib.request.urlopen(req) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raise CollibraError(f"{method} {path} -> {e.code}: {e.read()[:500].decode(errors='ignore')}") from None

    def get(self, path: str, **params) -> Any:
        return self.request("GET", path, params=params or None)

    def post(self, path: str, body: Any) -> Any:
        return self.request("POST", path, body)

    def paged(self, path: str, **params) -> list[dict]:
        out, offset = [], 0
        while True:
            d = self.get(path, limit=PAGE, offset=offset, **params)
            out.extend(d["results"])
            if len(d["results"]) < PAGE:
                return out
            offset += PAGE

    # ------------------------------------------------------------------ operating model
    @functools.cached_property
    def asset_types(self) -> dict[str, dict]:
        return {a["name"]: a for a in self.paged("/assetTypes")}

    @functools.cached_property
    def _asset_types_by_id(self) -> dict[str, dict]:
        return {a["id"]: a for a in self.asset_types.values()}

    @functools.cached_property
    def attribute_types(self) -> dict[str, dict]:
        return {a["name"]: a for a in self.paged("/attributeTypes")}

    @functools.cached_property
    def relation_types(self) -> list[dict]:
        return self.paged("/relationTypes")

    @functools.cached_property
    def domain_types(self) -> dict[str, dict]:
        return {d["name"]: d for d in self.paged("/domainTypes")}

    @functools.cached_property
    def roles(self) -> dict[str, dict]:
        return {r["name"]: r for r in self.paged("/roles")}

    @functools.cached_property
    def statuses(self) -> dict[str, dict]:
        return {s["name"]: s for s in self.paged("/statuses")}

    def ancestors(self, asset_type_name: str) -> list[str]:
        """Asset type and its parents, nearest first."""
        chain, cur = [], self.asset_types[asset_type_name]
        while cur:
            chain.append(cur["name"])
            parent = cur.get("parent")
            cur = self._asset_types_by_id.get(parent["id"]) if parent else None
        # The root "Asset" type is not returned by /assetTypes, but relation types use it.
        if "Asset" not in chain:
            chain.append("Asset")
        return chain

    def relation_type(self, source_type: str, role: str, target_type: str) -> tuple[dict, bool]:
        """Find the most specific relation type for concrete asset types.

        Returns (relation_type, reversed). reversed=True means the type is defined
        target->source with `role` as its coRole, so callers must swap source/target.
        """
        src_chain, tgt_chain = self.ancestors(source_type), self.ancestors(target_type)
        best = None
        for rt in self.relation_types:
            s, t = rt["sourceType"]["name"], rt["targetType"]["name"]
            for rev, (a, b, r) in enumerate([(s, t, rt["role"]), (t, s, rt["coRole"])]):
                if r.strip().lower() != role.lower() or a not in src_chain or b not in tgt_chain:
                    continue
                score = src_chain.index(a) + tgt_chain.index(b)
                if best is None or score < best[0]:
                    best = (score, rt, bool(rev))
        if not best:
            raise CollibraError(f"No relation type '{source_type} --{role}--> {target_type}'")
        return best[1], best[2]

    # ------------------------------------------------------------------ lookups
    def find_community(self, name: str) -> dict | None:
        res = self.get("/communities", name=name, nameMatchMode="EXACT")["results"]
        return res[0] if res else None

    def find_domain(self, name: str, community_id: str) -> dict | None:
        res = self.get("/domains", name=name, nameMatchMode="EXACT", communityId=community_id)["results"]
        return res[0] if res else None

    def find_asset(self, name: str, domain_id: str) -> dict | None:
        res = self.get("/assets", name=name, nameMatchMode="EXACT", domainId=domain_id)["results"]
        return res[0] if res else None

    def assets_in_community(self, community_id: str) -> list[dict]:
        return self.paged("/assets", communityId=community_id)

    def current_user(self) -> dict:
        return self.get("/users/current")

    def find_user(self, username: str) -> dict:
        res = self.get("/users", name=username, nameMatchMode="EXACT")["results"]
        if not res:
            raise CollibraError(f"Collibra user not found: {username}")
        return res[0]


def chunked(items: list, n: int = 200) -> Iterable[list]:
    for i in range(0, len(items), n):
        yield items[i:i + n]
