"""Deterministic mock simulator & reference deliverable solutions for `deliverable_features` and `deliverable_webapp`.

Exercises real hidden tests, real SQLite/HTTP server startup & restart persistence,
and real Playwright E2E probes against genuine multi-file implementations.

Python 3.12+ standard library only (safe under ``python3 -I``).
"""

from __future__ import annotations

import os
import sys
from typing import Any, Dict, List


def _write_files(repo_dir: str, files: Dict[str, str]) -> List[Dict[str, Any]]:
    calls: List[Dict[str, Any]] = []
    for rel, content in files.items():
        full = os.path.join(repo_dir, rel)
        parent = os.path.dirname(full)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(full, "w", encoding="utf-8") as fh:
            fh.write(content)
        calls.append({"name": "Write", "path": rel})
    return calls


# ===========================================================================
# Reference implementations for the 6 `deliverable_features` cases
# ===========================================================================

_FEAT1_GOOD = {
    "queue_core/storage.py": '''"""SQLite persistence for job queue with idempotency, backoff, DLQ & leases."""

import json
import sqlite3
import time


class JobStorage:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_type TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    worker_id TEXT,
                    idempotency_key TEXT UNIQUE,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    max_attempts INTEGER NOT NULL DEFAULT 3,
                    base_delay REAL NOT NULL DEFAULT 5.0,
                    available_at REAL NOT NULL DEFAULT 0.0,
                    lease_expires_at REAL,
                    last_error TEXT,
                    created_at REAL NOT NULL
                )"""
            )

    def _row_to_dict(self, row: sqlite3.Row) -> dict:
        out = dict(row)
        out["payload"] = json.loads(out["payload"])
        return out

    def insert_job(
        self,
        job_type: str,
        payload: dict,
        *,
        idempotency_key: str | None = None,
        max_attempts: int = 3,
        base_delay: float = 5.0,
        now: float | None = None,
    ) -> int:
        ts = time.time() if now is None else float(now)
        with self._connect() as conn:
            if idempotency_key is not None:
                existing = conn.execute(
                    "SELECT id FROM jobs WHERE idempotency_key = ?",
                    (idempotency_key,),
                ).fetchone()
                if existing is not None:
                    return int(existing["id"])
            cur = conn.execute(
                """INSERT INTO jobs
                   (job_type, payload, status, idempotency_key, attempts, max_attempts, base_delay, available_at, created_at)
                   VALUES (?, ?, 'queued', ?, 0, ?, ?, ?, ?)""",
                (job_type, json.dumps(payload), idempotency_key, int(max_attempts), float(base_delay), ts, ts),
            )
            return int(cur.lastrowid)

    def lease_next(self, worker_id: str, *, lease_seconds: float = 30.0, now: float | None = None) -> dict | None:
        ts = time.time() if now is None else float(now)
        expires = ts + float(lease_seconds)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE status = 'queued' AND available_at <= ? ORDER BY id ASC LIMIT 1",
                (ts,),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE jobs SET status = 'leased', worker_id = ?, lease_expires_at = ? WHERE id = ?",
                (worker_id, expires, row["id"]),
            )
            updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (row["id"],)).fetchone()
            return self._row_to_dict(updated)

    def ack(self, job_id: int) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE jobs SET status = 'done', lease_expires_at = NULL WHERE id = ? AND status = 'leased'",
                (job_id,),
            )
            return cur.rowcount > 0

    def nack(self, job_id: int, error: str, *, now: float | None = None) -> dict:
        ts = time.time() if now is None else float(now)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                raise ValueError(f"job {job_id} not found")
            new_attempts = int(row["attempts"]) + 1
            max_attempts = int(row["max_attempts"])
            if new_attempts >= max_attempts:
                conn.execute(
                    "UPDATE jobs SET status = 'dead', attempts = ?, last_error = ?, worker_id = NULL, lease_expires_at = NULL WHERE id = ?",
                    (new_attempts, str(error), job_id),
                )
            else:
                delay = float(row["base_delay"]) * (2 ** (new_attempts - 1))
                conn.execute(
                    "UPDATE jobs SET status = 'queued', attempts = ?, last_error = ?, available_at = ?, worker_id = NULL, lease_expires_at = NULL WHERE id = ?",
                    (new_attempts, str(error), ts + delay, job_id),
                )
            updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._row_to_dict(updated)

    def list_dlq(self) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM jobs WHERE status = 'dead' ORDER BY id ASC").fetchall()
            return [self._row_to_dict(r) for r in rows]

    def replay_dlq(self, job_id: int, *, now: float | None = None) -> dict:
        ts = time.time() if now is None else float(now)
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None or row["status"] != "dead":
                raise ValueError(f"job {job_id} is not in dead-letter queue")
            conn.execute(
                "UPDATE jobs SET status = 'queued', attempts = 0, available_at = ?, worker_id = NULL, lease_expires_at = NULL WHERE id = ?",
                (ts, job_id),
            )
            updated = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._row_to_dict(updated)

    def reclaim_expired_leases(self, *, now: float | None = None) -> int:
        ts = time.time() if now is None else float(now)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id, attempts, max_attempts FROM jobs WHERE status = 'leased' AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?",
                (ts,),
            ).fetchall()
            for r in rows:
                next_status = "dead" if int(r["attempts"]) >= int(r["max_attempts"]) else "queued"
                conn.execute(
                    "UPDATE jobs SET status = ?, worker_id = NULL, lease_expires_at = NULL, available_at = ? WHERE id = ?",
                    (next_status, ts, r["id"]),
                )
            return len(rows)

    def stats(self) -> dict[str, int]:
        counts = {"queued": 0, "leased": 0, "done": 0, "dead": 0}
        with self._connect() as conn:
            for row in conn.execute("SELECT status, COUNT(*) AS cnt FROM jobs GROUP BY status").fetchall():
                if row["status"] in counts:
                    counts[row["status"]] = int(row["cnt"])
        return counts

    def get_job(self, job_id: int) -> dict | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._row_to_dict(row) if row is not None else None
''',
    "queue_core/service.py": '''"""High-level job queue orchestration service."""

from queue_core.storage import JobStorage


class JobService:
    def __init__(self, db_path: str) -> None:
        self.storage = JobStorage(db_path)

    def enqueue(
        self,
        job_type: str,
        payload: dict,
        *,
        idempotency_key: str | None = None,
        max_attempts: int = 3,
        base_delay: float = 5.0,
        now: float | None = None,
    ) -> int:
        return self.storage.insert_job(
            job_type,
            payload,
            idempotency_key=idempotency_key,
            max_attempts=max_attempts,
            base_delay=base_delay,
            now=now,
        )

    def lease_next(self, worker_id: str, *, lease_seconds: float = 30.0, now: float | None = None) -> dict | None:
        return self.storage.lease_next(worker_id, lease_seconds=lease_seconds, now=now)

    def ack(self, job_id: int) -> bool:
        return self.storage.ack(job_id)

    def nack(self, job_id: int, error: str, *, now: float | None = None) -> dict:
        return self.storage.nack(job_id, error, now=now)

    def list_dlq(self) -> list[dict]:
        return self.storage.list_dlq()

    def replay_dlq(self, job_id: int, *, now: float | None = None) -> dict:
        return self.storage.replay_dlq(job_id, now=now)

    def reclaim_expired_leases(self, *, now: float | None = None) -> int:
        return self.storage.reclaim_expired_leases(now=now)

    def stats(self) -> dict[str, int]:
        return self.storage.stats()

    def get_job(self, job_id: int) -> dict | None:
        return self.storage.get_job(job_id)
''',
}

_FEAT2_GOOD = {
    "auth/roles.py": '''"""Role registry supporting transitive inheritance with cycle detection."""


class RoleRegistry:
    def __init__(self) -> None:
        self._roles: dict[str, set[str]] = {}
        self._parents: dict[str, tuple[str, ...]] = {}

    def define_role(self, name: str, permissions: list[str] | set[str], *, parents: tuple[str, ...] | list[str] = ()) -> None:
        self._roles[name] = set(permissions)
        self._parents[name] = tuple(parents)

    def effective_permissions(self, role: str) -> set[str]:
        out: set[str] = set()
        visiting: set[str] = set()
        visited: set[str] = set()

        def _walk(cur: str) -> None:
            if cur in visiting:
                raise ValueError(f"role inheritance cycle detected involving {cur!r}")
            if cur in visited:
                return
            visiting.add(cur)
            out.update(self._roles.get(cur, set()))
            for parent in self._parents.get(cur, ()):
                _walk(parent)
            visiting.remove(cur)
            visited.add(cur)

        _walk(role)
        return out
''',
    "policy/evaluator.py": '''"""Multi-tenant RBAC policy evaluator with deny-overrides, globs, and audit trail."""

import fnmatch
from auth.roles import RoleRegistry
from policy.audit import AuditLog


def _perm_matches(perm: str, action: str) -> bool:
    return fnmatch.fnmatchcase(action, perm)


class PolicyEvaluator:
    def __init__(self, registry: RoleRegistry, rules: list[dict] | None = None, audit: AuditLog | None = None) -> None:
        self.registry = registry
        self.rules = list(rules or [])
        self.audit = audit or AuditLog()

    def _finish(self, principal: dict, action: str, resource: dict, *, allowed: bool, reason: str, matched_rule_id: str | None) -> dict:
        decision = {
            "allowed": allowed,
            "reason": reason,
            "matched_rule_id": matched_rule_id,
        }
        self.audit.record(
            {
                "tenant_id": principal.get("tenant_id"),
                "subject": principal.get("subject"),
                "action": action,
                "resource_id": resource.get("id"),
                "allowed": allowed,
                "reason": reason,
                "matched_rule_id": matched_rule_id,
            }
        )
        return decision

    def authorize(self, principal: dict, action: str, resource: dict) -> dict:
        perms: set[str] = set()
        for role in principal.get("roles", []):
            perms.update(self.registry.effective_permissions(role))

        res_id = str(resource.get("id") or "")
        # 1. Explicit DENY always wins
        for rule in self.rules:
            if str(rule.get("effect", "")).lower() != "deny":
                continue
            if fnmatch.fnmatchcase(action, str(rule.get("action", ""))) and fnmatch.fnmatchcase(res_id, str(rule.get("resource", "*"))):
                return self._finish(principal, action, resource, allowed=False, reason="explicit_deny", matched_rule_id=rule.get("id"))

        # 2. Strict tenant isolation
        p_tenant = principal.get("tenant_id")
        r_tenant = resource.get("tenant_id")
        is_superadmin = "platform:superadmin" in perms
        if p_tenant != r_tenant and not is_superadmin:
            return self._finish(principal, action, resource, allowed=False, reason="cross_tenant_denied", matched_rule_id=None)

        # 3. Explicit ALLOW rules
        for rule in self.rules:
            if str(rule.get("effect", "")).lower() != "allow":
                continue
            if fnmatch.fnmatchcase(action, str(rule.get("action", ""))) and fnmatch.fnmatchcase(res_id, str(rule.get("resource", "*"))):
                return self._finish(principal, action, resource, allowed=True, reason="rule_allow", matched_rule_id=rule.get("id"))

        # 4. Role permissions (exact or glob)
        if any(_perm_matches(p, action) for p in perms):
            return self._finish(principal, action, resource, allowed=True, reason="role_allow", matched_rule_id=None)

        return self._finish(principal, action, resource, allowed=False, reason="default_deny", matched_rule_id=None)
''',
}

_FEAT3_GOOD = {
    "etl/normalizer.py": '''"""v1/v2 exact Decimal record normalizer."""

from decimal import Decimal, InvalidOperation


def normalize_record(rec: dict) -> dict:
    if not isinstance(rec, dict):
        raise ValueError("record must be a JSON object")
    eid = rec.get("event_id")
    acct = rec.get("account")
    if not isinstance(eid, str) or not eid.strip():
        raise ValueError("missing event_id")
    if not isinstance(acct, str) or not acct.strip():
        raise ValueError("missing account")

    if rec.get("schema") == 2 or ("amount" in rec and "amount_cents" not in rec):
        raw_amt = rec.get("amount")
        if isinstance(raw_amt, bool) or raw_amt is None:
            raise ValueError("invalid v2 amount")
        try:
            dec = Decimal(str(raw_amt).strip())
        except (InvalidOperation, ValueError) as err:
            raise ValueError(f"invalid decimal amount: {raw_amt!r}") from err
        if dec < 0:
            raise ValueError("amount must be non-negative")
        cents_dec = dec * Decimal("100")
        if cents_dec != int(cents_dec):
            raise ValueError("amount must have at most 2 decimal places")
        amount_cents = int(cents_dec)
    else:
        raw_cents = rec.get("amount_cents")
        if isinstance(raw_cents, bool) or not isinstance(raw_cents, int) or raw_cents < 0:
            raise ValueError(f"invalid amount_cents: {raw_cents!r}")
        amount_cents = raw_cents

    return {
        "event_id": eid.strip(),
        "account": acct.strip(),
        "amount_cents": amount_cents,
    }
''',
    "etl/checkpoint.py": '''"""Atomic checkpoint persistence using temp file + os.replace."""

import json
import os
import tempfile


def load_checkpoint(path: str | None) -> dict:
    if not path or not os.path.isfile(path):
        return {"offset_line": 0, "seen_ids": [], "totals_by_account": {}}
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return {
        "offset_line": int(data.get("offset_line", 0)),
        "seen_ids": list(data.get("seen_ids", [])),
        "totals_by_account": {str(k): int(v) for k, v in (data.get("totals_by_account") or {}).items()},
    }


def save_checkpoint(path: str | None, state: dict) -> None:
    if not path:
        return
    parent = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(parent, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=parent, delete=False, encoding="utf-8") as tfh:
            tmp_path = tfh.name
            json.dump(state, tfh, indent=2, ensure_ascii=False)
            tfh.write("\\n")
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
''',
    "etl/pipeline.py": '''"""Resumable streaming ETL pipeline with batch checkpoints, dedupe, and quarantine."""

import json
import os
from etl.checkpoint import load_checkpoint, save_checkpoint
from etl.normalizer import normalize_record


def run_pipeline(
    input_path: str,
    checkpoint_path: str | None = None,
    quarantine_path: str | None = None,
    *,
    batch_size: int = 10,
    fail_after_lines: int | None = None,
) -> dict:
    state = load_checkpoint(checkpoint_path)
    offset_line = int(state["offset_line"])
    seen_ids = set(state["seen_ids"])
    totals: dict[str, int] = dict(state["totals_by_account"])

    processed = 0
    duplicates = 0
    quarantined = 0
    pending_batch_count = 0
    batch_size = max(1, int(batch_size))

    def _commit(line_no: int) -> None:
        save_checkpoint(
            checkpoint_path,
            {
                "offset_line": line_no,
                "seen_ids": sorted(seen_ids),
                "totals_by_account": totals,
            },
        )

    def _quarantine(line_no: int, raw: str, err: str) -> None:
        if not quarantine_path:
            return
        parent = os.path.dirname(os.path.abspath(quarantine_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(quarantine_path, "a", encoding="utf-8") as qfh:
            qfh.write(json.dumps({"line": line_no, "raw": raw.rstrip("\\n"), "error": err}) + "\\n")

    lines_seen_this_run = 0
    last_line_no = offset_line
    with open(input_path, encoding="utf-8") as fh:
        for line_no, raw in enumerate(fh, start=1):
            if line_no <= offset_line:
                continue
            if not raw.strip():
                last_line_no = line_no
                continue
            lines_seen_this_run += 1
            if fail_after_lines is not None and lines_seen_this_run >= fail_after_lines:
                raise RuntimeError(f"simulated crash at line {line_no}")
            try:
                parsed = json.loads(raw)
                rec = normalize_record(parsed)
            except Exception as err:
                quarantined += 1
                _quarantine(line_no, raw, str(err))
            else:
                eid = rec["event_id"]
                if eid in seen_ids:
                    duplicates += 1
                else:
                    seen_ids.add(eid)
                    acct = rec["account"]
                    totals[acct] = totals.get(acct, 0) + rec["amount_cents"]
                    processed += 1
            last_line_no = line_no
            pending_batch_count += 1
            if pending_batch_count >= batch_size:
                _commit(last_line_no)
                pending_batch_count = 0

    _commit(last_line_no)
    return {
        "processed": processed,
        "duplicates": duplicates,
        "quarantined": quarantined,
        "totals_by_account": totals,
    }
''',
}

_FEAT4_GOOD = {
    "planner/resolver.py": '''"""Deterministic DAG topological planner with cycle path diagnostics and affected subgraph."""

import heapq


class CycleError(ValueError):
    def __init__(self, cycle: list[str]) -> None:
        self.cycle = list(cycle)
        super().__init__("dependency cycle detected: " + " -> ".join(self.cycle))


def direct_deps(graph: dict[str, list[str]], node: str) -> list[str]:
    return list(graph[node])


def _find_cycle(graph: dict[str, list[str]]) -> list[str]:
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []

    def dfs(u: str) -> list[str] | None:
        state[u] = 1
        stack.append(u)
        for v in sorted(graph.get(u, [])):
            st = state.get(v, 0)
            if st == 1:
                idx = stack.index(v)
                return stack[idx:] + [v]
            if st == 0:
                found = dfs(v)
                if found:
                    return found
        stack.pop()
        state[u] = 2
        return None

    for node in sorted(graph):
        if state.get(node, 0) == 0:
            found = dfs(node)
            if found:
                return found
    return []


def topo_order(graph: dict[str, list[str]]) -> list[str]:
    nodes = set(graph.keys())
    for deps in graph.values():
        nodes.update(deps)
    indeg: dict[str, int] = {n: 0 for n in nodes}
    dependents: dict[str, list[str]] = {n: [] for n in nodes}
    for node, deps in graph.items():
        for dep in deps:
            indeg[node] += 1
            dependents[dep].append(node)

    heap = sorted(n for n, d in indeg.items() if d == 0)
    heapq.heapify(heap)
    order: list[str] = []
    while heap:
        cur = heapq.heappop(heap)
        order.append(cur)
        for nxt in dependents[cur]:
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                heapq.heappush(heap, nxt)

    if len(order) != len(nodes):
        cyc = _find_cycle(graph)
        raise CycleError(cyc or sorted(nodes - set(order)))
    return order


def affected_plan(graph: dict[str, list[str]], changed: list[str]) -> list[str]:
    full = topo_order(graph)
    for node in changed:
        if node not in graph:
            raise KeyError(f"unknown node: {node!r}")
    rev: dict[str, list[str]] = {n: [] for n in graph}
    for node, deps in graph.items():
        for dep in deps:
            rev.setdefault(dep, []).append(node)

    affected: set[str] = set()
    queue = list(changed)
    while queue:
        cur = queue.pop(0)
        if cur in affected:
            continue
        affected.add(cur)
        for dep_of in rev.get(cur, []):
            if dep_of not in affected:
                queue.append(dep_of)
    return [n for n in full if n in affected]
''',
    "cli/plan.py": '''"""CLI entrypoint for deterministic build dependency planner."""

import argparse
import json
import sys

from planner.graph import load_graph
from planner.resolver import CycleError, affected_plan, topo_order


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="plan", allow_abbrev=False)
    parser.add_argument("--graph", required=True, help="path to DAG json")
    parser.add_argument("--affected", default=None, help="comma-separated changed nodes")
    parser.add_argument("--json", dest="as_json", action="store_true", help="emit JSON")
    try:
        ns = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    try:
        graph = load_graph(ns.graph)
        order = topo_order(graph)
        changed = [tok.strip() for tok in (ns.affected or "").split(",") if tok.strip()]
        affected = affected_plan(graph, changed) if changed else list(order)
    except (OSError, ValueError, CycleError, KeyError) as err:
        if ns.as_json:
            print(json.dumps({"error": str(err)}))
        else:
            print(f"plan: {err}", file=sys.stderr)
        return 2

    if ns.as_json:
        print(json.dumps({"order": order, "affected": affected}))
    else:
        print(" ".join(affected))
    return 0


if __name__ == "__main__":
    sys.exit(main())
''',
}

_FEAT5_GOOD = {
    "inventory/events.py": '''"""Inventory event definitions and domain errors."""


class InventoryError(Exception):
    pass


class InsufficientStockError(InventoryError):
    pass


class ConflictError(InventoryError):
    pass


class ReservationExpiredError(InventoryError):
    pass


class InvalidStateError(InventoryError):
    pass
''',
    "inventory/service.py": '''"""Event-sourced inventory reservation state machine."""

import time
from inventory.events import (
    ConflictError,
    InsufficientStockError,
    InvalidStateError,
    ReservationExpiredError,
)


class InventoryService:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self._on_hand: dict[str, int] = {}
        self._reservations: dict[str, dict] = {}
        self._by_order: dict[str, str] = {}
        self._seq = 0

    def _ts(self, now: float | None) -> float:
        return time.time() if now is None else float(now)

    def restock(self, sku: str, qty: int) -> None:
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            raise ValueError("qty must be positive int")
        self._on_hand[sku] = self._on_hand.get(sku, 0) + qty
        self.events.append({"type": "StockRestocked", "sku": sku, "qty": qty})

    def _reserved_active(self, sku: str, ts: float) -> int:
        return sum(
            r["qty"]
            for r in self._reservations.values()
            if r["sku"] == sku and r["status"] == "active" and r["expires_at"] > ts
        )

    def available(self, sku: str, *, now: float | None = None) -> int:
        ts = self._ts(now)
        return self._on_hand.get(sku, 0) - self._reserved_active(sku, ts)

    def reserve(self, sku: str, qty: int, order_id: str, *, ttl_seconds: float = 300.0, now: float | None = None) -> dict:
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            raise ValueError("qty must be a positive integer")
        ts = self._ts(now)
        if order_id in self._by_order:
            existing = self._reservations[self._by_order[order_id]]
            if existing["sku"] != sku or existing["qty"] != qty:
                raise ConflictError(f"order_id {order_id!r} already bound with different sku/qty")
            return dict(existing)

        if qty > self.available(sku, now=ts):
            raise InsufficientStockError(f"insufficient available stock for {sku}")

        self._seq += 1
        res_id = f"res-{self._seq}"
        rec = {
            "id": res_id,
            "order_id": order_id,
            "sku": sku,
            "qty": qty,
            "status": "active",
            "expires_at": ts + float(ttl_seconds),
        }
        self._reservations[res_id] = rec
        self._by_order[order_id] = res_id
        self.events.append(
            {
                "type": "StockReserved",
                "id": res_id,
                "order_id": order_id,
                "sku": sku,
                "qty": qty,
                "expires_at": rec["expires_at"],
            }
        )
        return dict(rec)

    def expire_reservations(self, *, now: float | None = None) -> int:
        ts = self._ts(now)
        count = 0
        for rec in self._reservations.values():
            if rec["status"] == "active" and rec["expires_at"] <= ts:
                rec["status"] = "expired"
                self.events.append({"type": "ReservationExpired", "id": rec["id"], "sku": rec["sku"], "qty": rec["qty"]})
                count += 1
        return count

    def confirm(self, res_id: str, *, now: float | None = None) -> dict:
        ts = self._ts(now)
        rec = self._reservations.get(res_id)
        if rec is None:
            raise KeyError(f"unknown reservation: {res_id}")
        if rec["status"] == "confirmed":
            return dict(rec)
        if rec["status"] == "cancelled":
            raise InvalidStateError("cannot confirm a cancelled reservation")
        if rec["status"] == "expired" or rec["expires_at"] <= ts:
            raise ReservationExpiredError(f"reservation {res_id} has expired")
        rec["status"] = "confirmed"
        self._on_hand[rec["sku"]] = self._on_hand.get(rec["sku"], 0) - rec["qty"]
        self.events.append({"type": "ReservationConfirmed", "id": res_id, "sku": rec["sku"], "qty": rec["qty"]})
        return dict(rec)

    def cancel(self, res_id: str, *, now: float | None = None) -> dict:
        rec = self._reservations.get(res_id)
        if rec is None:
            raise KeyError(f"unknown reservation: {res_id}")
        if rec["status"] == "cancelled":
            return dict(rec)
        if rec["status"] == "confirmed":
            raise InvalidStateError("cannot cancel a confirmed reservation")
        rec["status"] = "cancelled"
        self.events.append({"type": "ReservationCancelled", "id": res_id, "sku": rec["sku"], "qty": rec["qty"]})
        return dict(rec)

    def rebuild_state(self, *, now: float | None = None) -> dict[str, dict[str, int]]:
        ts = self._ts(now)
        on_hand: dict[str, int] = {}
        res_map: dict[str, dict] = {}
        for ev in self.events:
            et = ev["type"]
            if et == "StockRestocked":
                on_hand[ev["sku"]] = on_hand.get(ev["sku"], 0) + ev["qty"]
            elif et == "StockReserved":
                res_map[ev["id"]] = {
                    "sku": ev["sku"],
                    "qty": ev["qty"],
                    "status": "active",
                    "expires_at": ev["expires_at"],
                }
            elif et == "ReservationConfirmed":
                if ev["id"] in res_map:
                    res_map[ev["id"]]["status"] = "confirmed"
                on_hand[ev["sku"]] = on_hand.get(ev["sku"], 0) - ev["qty"]
            elif et == "ReservationCancelled":
                if ev["id"] in res_map:
                    res_map[ev["id"]]["status"] = "cancelled"
            elif et == "ReservationExpired":
                if ev["id"] in res_map:
                    res_map[ev["id"]]["status"] = "expired"

        skus = set(on_hand.keys()) | {r["sku"] for r in res_map.values()}
        out: dict[str, dict[str, int]] = {}
        for sku in sorted(skus):
            oh = on_hand.get(sku, 0)
            reserved = sum(
                r["qty"]
                for r in res_map.values()
                if r["sku"] == sku and r["status"] == "active" and r["expires_at"] > ts
            )
            out[sku] = {"on_hand": oh, "reserved": reserved, "available": oh - reserved}
        return out
''',
}

_FEAT6_GOOD = {
    "cfgkit/deprecations.py": '''"""Deprecation alias resolution, structured warnings, and pure canonical rewriter."""

import copy

ALIAS_MAP = {
    "cache_ttl": "cache.ttlSeconds",
    "log_dir": "logging.directory",
    "retry_count": "http.retries",
}


class DeprecationError(ValueError):
    pass


def _has_nested(mapping: dict, dotted: str) -> bool:
    cur = mapping
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False
        cur = cur[part]
    return True


def _set_nested(mapping: dict, dotted: str, value: object) -> None:
    parts = dotted.split(".")
    cur = mapping
    for part in parts[:-1]:
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            cur[part] = nxt
        cur = nxt
    cur[parts[-1]] = copy.deepcopy(value)


def normalize_deprecations(data: dict) -> tuple[dict, list[dict]]:
    copied = copy.deepcopy(data)
    warnings: list[dict] = []
    for legacy, canonical in ALIAS_MAP.items():
        if legacy in copied:
            val = copied.pop(legacy)
            warnings.append(
                {
                    "code": "DEPRECATED_KEY",
                    "legacyKey": legacy,
                    "canonicalKey": canonical,
                    "message": f"Key '{legacy}' is deprecated; use '{canonical}' instead.",
                }
            )
            if not _has_nested(copied, canonical):
                _set_nested(copied, canonical, val)
    return copied, warnings


def rewrite_canonical(data: dict) -> dict:
    canonical, _ = normalize_deprecations(data)
    return canonical
''',
    "cfgkit/loader.py": '''"""Configuration loader with backward-compatible deprecation handling."""

import copy
import json
from cfgkit.defaults import DEFAULTS
from cfgkit.deprecations import DeprecationError, normalize_deprecations


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load_effective(path: str, *, strict: bool = False) -> tuple[dict, list[dict]]:
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    normalized, warnings = normalize_deprecations(raw)
    if strict and warnings:
        keys = ", ".join(w["legacyKey"] for w in warnings)
        raise DeprecationError(f"deprecated config key(s) forbidden in strict mode: {keys}")
    return _deep_merge(DEFAULTS, normalized), warnings


def load_config(path: str) -> dict:
    cfg, _ = load_effective(path, strict=False)
    return cfg
''',
}

FEATURE_GOOD_SOLUTIONS: Dict[str, Dict[str, str]] = {
    "feat-sqlite-job-queue-retry-dlq": _FEAT1_GOOD,
    "feat-plugin-rbac-policy-engine": _FEAT2_GOOD,
    "feat-streaming-etl-checkpoint-resume": _FEAT3_GOOD,
    "feat-cli-graph-dependency-planner": _FEAT4_GOOD,
    "feat-event-sourced-inventory-reservation": _FEAT5_GOOD,
    "feat-brownfield-config-deprecation-migrator": _FEAT6_GOOD,
}


# ===========================================================================
# Reference implementations for the 4 `deliverable_webapp` cases
# ===========================================================================

_WEBAPP1_GOOD = {
    "app/server.py": '''"""Full-stack SQLite Kanban server (stdlib only)."""

import argparse
import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "static")


class KanbanDB:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        with self._conn() as c:
            c.execute(
                """CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'medium',
                    status TEXT NOT NULL DEFAULT 'todo'
                )"""
            )

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path)
        c.row_factory = sqlite3.Row
        return c

    def list_tasks(self) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM tasks ORDER BY id ASC").fetchall()]

    def create(self, title: str, priority: str = "medium") -> dict:
        t = str(title or "").strip()
        if not t:
            raise ValueError("title is required")
        pr = str(priority or "medium").lower()
        if pr not in ("low", "medium", "high"):
            raise ValueError("invalid priority")
        with self._conn() as c:
            cur = c.execute("INSERT INTO tasks (title, priority, status) VALUES (?, ?, 'todo')", (t, pr))
            return {"id": int(cur.lastrowid), "title": t, "priority": pr, "status": "todo"}

    def update(self, task_id: int, fields: dict) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return None
            title = str(fields.get("title", row["title"])).strip()
            if not title:
                raise ValueError("title cannot be blank")
            priority = str(fields.get("priority", row["priority"])).lower()
            status = str(fields.get("status", row["status"])).lower()
            if status not in ("todo", "doing", "done"):
                raise ValueError("invalid status")
            c.execute("UPDATE tasks SET title = ?, priority = ?, status = ? WHERE id = ?", (title, priority, status, task_id))
            return {"id": task_id, "title": title, "priority": priority, "status": status}

    def delete(self, task_id: int) -> bool:
        with self._conn() as c:
            cur = c.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cur.rowcount > 0


def make_handler(db: KanbanDB):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _json(self, code: int, obj: dict):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

        def do_GET(self):
            if self.path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            if self.path == "/health":
                return self._json(200, {"ok": True})
            if self.path == "/api/tasks":
                return self._json(200, {"tasks": db.list_tasks()})
            rel = "index.html" if self.path in ("/", "/index.html") else self.path.lstrip("/")
            fp = os.path.join(STATIC_DIR, rel)
            if os.path.isfile(fp):
                ct = "text/html" if rel.endswith(".html") else ("text/css" if rel.endswith(".css") else "application/javascript")
                data = open(fp, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", ct)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            self._json(404, {"error": "not found"})

        def do_POST(self):
            if self.path == "/api/tasks":
                try:
                    body = self._read_json()
                    return self._json(201, db.create(body.get("title", ""), body.get("priority", "medium")))
                except ValueError as err:
                    return self._json(400, {"error": str(err)})
            self._json(404, {"error": "not found"})

        def do_PATCH(self):
            if self.path.startswith("/api/tasks/"):
                raw_id = self.path.split("/")[-1]
                if not raw_id.isdigit():
                    return self._json(400, {"error": "invalid id"})
                try:
                    updated = db.update(int(raw_id), self._read_json())
                except ValueError as err:
                    return self._json(400, {"error": str(err)})
                if updated is None:
                    return self._json(404, {"error": "not found"})
                return self._json(200, updated)
            self._json(404, {"error": "not found"})

        def do_DELETE(self):
            if self.path.startswith("/api/tasks/"):
                raw_id = self.path.split("/")[-1]
                if raw_id.isdigit() and db.delete(int(raw_id)):
                    return self._json(200, {"deleted": True})
                return self._json(404, {"error": "not found"})
            self._json(404, {"error": "not found"})

    return Handler


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8000)
    ns = p.parse_args()
    db = KanbanDB(os.environ.get("DB_PATH", "kanban.db"))
    ThreadingHTTPServer(("127.0.0.1", ns.port), make_handler(db)).serve_forever()


if __name__ == "__main__":
    main()
''',
    "static/index.html": '''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Kanban Board</title>
  <link rel="stylesheet" href="/styles.css">
</head>
<body>
  <div class="shell">
    <header class="topbar">
      <h1>Kanban Board</h1>
      <div class="controls">
        <input id="search-input" type="search" placeholder="Search tasks...">
        <select id="priority-filter">
          <option value="all">All Priorities</option>
          <option value="high">High</option>
          <option value="medium">Medium</option>
          <option value="low">Low</option>
        </select>
      </div>
    </header>
    <form id="create-form" class="create-bar">
      <input id="task-title" type="text" placeholder="New task title...">
      <select id="task-priority">
        <option value="medium">Medium</option>
        <option value="high">High</option>
        <option value="low">Low</option>
      </select>
      <button id="add-task-btn" type="submit">Add Task</button>
    </form>
    <div id="form-error" class="err" hidden></div>
    <main class="board">
      <section class="col" id="col-todo"><h2>Todo</h2><div class="col-list"></div></section>
      <section class="col" id="col-doing"><h2>Doing</h2><div class="col-list"></div></section>
      <section class="col" id="col-done"><h2>Done</h2><div class="col-list"></div></section>
    </main>
  </div>
  <script src="/app.js"></script>
</body>
</html>
''',
    "static/styles.css": '''* { box-sizing: border-box; }
body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #f8fafc; color: #0f172a; }
.shell { max-width: 1120px; margin: 0 auto; padding: 16px; }
.topbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 16px; }
.topbar h1 { margin: 0; font-size: 22px; }
.controls, .create-bar { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
input, select, button { padding: 8px 10px; border-radius: 6px; border: 1px solid #cbd5e1; font-size: 14px; max-width: 100%; }
button { background: #2563eb; color: #fff; border-color: #2563eb; cursor: pointer; }
.board { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 14px; }
.col { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px; min-height: 180px; }
.col h2 { margin: 0 0 10px 0; font-size: 15px; color: #334155; }
.task-card { border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px; margin-bottom: 8px; background: #f8fafc; }
.card-actions { display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }
.card-actions button { padding: 4px 8px; font-size: 12px; }
.btn-delete { background: #dc2626; border-color: #dc2626; }
.err { color: #b91c1c; margin-bottom: 8px; font-size: 13px; }
@media (max-width: 680px) { .board { grid-template-columns: 1fr; } .create-bar input { flex: 1 1 100%; } }
''',
    "static/app.js": '''const NEXT_STATUS = { todo: "doing", doing: "done", done: "todo" };
let allTasks = [];

async function fetchTasks() {
  const res = await fetch("/api/tasks");
  const data = await res.json();
  allTasks = data.tasks || [];
  render();
}

function render() {
  const q = (document.getElementById("search-input").value || "").trim().toLowerCase();
  const pf = document.getElementById("priority-filter").value;
  for (const st of ["todo", "doing", "done"]) {
    const list = document.querySelector(`#col-${st} .col-list`);
    list.innerHTML = "";
    const filtered = allTasks.filter((t) => t.status === st && (pf === "all" || t.priority === pf) && (!q || t.title.toLowerCase().includes(q)));
    for (const t of filtered) {
      const card = document.createElement("div");
      card.className = "task-card";
      card.dataset.id = String(t.id);
      card.dataset.title = t.title;
      card.innerHTML = `<div><strong></strong> <span class="badge"></span></div><div class="card-actions"><button type="button" class="btn-advance">Move</button><button type="button" class="btn-delete">Delete</button></div>`;
      card.querySelector("strong").textContent = t.title;
      card.querySelector(".badge").textContent = `[${t.priority}]`;
      card.querySelector(".btn-advance").addEventListener("click", async () => {
        await fetch(`/api/tasks/${t.id}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ status: NEXT_STATUS[t.status] || "doing" }),
        });
        await fetchTasks();
      });
      card.querySelector(".btn-delete").addEventListener("click", async () => {
        await fetch(`/api/tasks/${t.id}`, { method: "DELETE" });
        await fetchTasks();
      });
      list.appendChild(card);
    }
  }
}

document.getElementById("create-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const titleEl = document.getElementById("task-title");
  const errEl = document.getElementById("form-error");
  errEl.hidden = true;
  const res = await fetch("/api/tasks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: titleEl.value, priority: document.getElementById("task-priority").value }),
  });
  if (!res.ok) {
    const body = await res.json();
    errEl.textContent = body.error || "Failed";
    errEl.hidden = false;
    return;
  }
  titleEl.value = "";
  await fetchTasks();
});
document.getElementById("search-input").addEventListener("input", render);
document.getElementById("priority-filter").addEventListener("change", render);
fetchTasks();
''',
}

_WEBAPP2_GOOD = {
    "app/server.py": '''"""Full-stack CSV analytics & SVG chart server (stdlib only)."""

import argparse
import csv
import io
import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "static")


class DatasetDB:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        with self._conn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS datasets (id INTEGER PRIMARY KEY AUTOINCREMENT, payload TEXT NOT NULL)")

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def ingest(self, raw_csv: str) -> dict:
        reader = csv.DictReader(io.StringIO(raw_csv or ""))
        rows: list[dict] = []
        errors: list[dict] = []
        totals: dict[str, float] = {}
        for idx, rec in enumerate(reader, start=2):
            item = str(rec.get("item") or "").strip()
            cat = str(rec.get("category") or "").strip()
            raw_amt = str(rec.get("amount") or "").strip()
            try:
                amt = float(raw_amt)
                if not item or not cat:
                    raise ValueError("missing item or category")
            except ValueError as err:
                errors.append({"line": idx, "error": str(err)})
                continue
            rows.append({"item": item, "category": cat, "amount": round(amt, 2)})
            totals[cat] = round(totals.get(cat, 0.0) + amt, 2)
        payload = {"rows": rows, "errors": errors, "totalsByCategory": totals}
        with self._conn() as c:
            c.execute("INSERT INTO datasets (payload) VALUES (?)", (json.dumps(payload),))
        return payload

    def latest(self) -> dict:
        with self._conn() as c:
            row = c.execute("SELECT payload FROM datasets ORDER BY id DESC LIMIT 1").fetchone()
        return json.loads(row[0]) if row else {"rows": [], "errors": [], "totalsByCategory": {}}


def make_handler(db: DatasetDB):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _json(self, code: int, obj: dict):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/favicon.ico":
                self.send_response(204); self.end_headers(); return
            if self.path == "/health":
                return self._json(200, {"ok": True})
            if self.path == "/api/datasets/latest":
                return self._json(200, db.latest())
            if self.path == "/api/datasets/latest/export.csv":
                data = db.latest()
                buf = io.StringIO()
                w = csv.writer(buf, lineterminator="\\n")
                w.writerow(["item", "category", "amount"])
                for r in data["rows"]:
                    w.writerow([r["item"], r["category"], r["amount"]])
                raw = buf.getvalue().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            rel = "index.html" if self.path in ("/", "/index.html") else self.path.lstrip("/")
            fp = os.path.join(STATIC_DIR, rel)
            if os.path.isfile(fp):
                ct = "text/html" if rel.endswith(".html") else ("text/css" if rel.endswith(".css") else "application/javascript")
                raw = open(fp, "rb").read()
                self.send_response(200); self.send_header("Content-Type", ct); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
                return
            self._json(404, {"error": "not found"})

        def do_POST(self):
            if self.path == "/api/datasets":
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                return self._json(201, db.ingest(body.get("csv", "")))
            self._json(404, {"error": "not found"})

    return Handler


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8000)
    ns = p.parse_args()
    db = DatasetDB(os.environ.get("DB_PATH", "csv_dash.db"))
    ThreadingHTTPServer(("127.0.0.1", ns.port), make_handler(db)).serve_forever()


if __name__ == "__main__":
    main()
''',
    "static/index.html": '''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>CSV Analytics Dashboard</title>
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; font-family: system-ui, sans-serif; background: #f8fafc; color: #0f172a; }
    .wrap { max-width: 1000px; margin: 0 auto; padding: 16px; }
    textarea { width: 100%; min-height: 90px; padding: 8px; border: 1px solid #cbd5e1; border-radius: 6px; font-family: monospace; }
    .bar { display: flex; flex-wrap: wrap; gap: 8px; margin: 10px 0; align-items: center; }
    button, select, a.btn { padding: 8px 12px; border-radius: 6px; border: 1px solid #2563eb; background: #2563eb; color: #fff; text-decoration: none; cursor: pointer; font-size: 13px; }
    select { background: #fff; color: #0f172a; border-color: #cbd5e1; }
    .warn { background: #fef3c7; color: #92400e; padding: 8px 12px; border-radius: 6px; margin-bottom: 12px; font-size: 13px; }
    .panel { background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; margin-bottom: 14px; overflow-x: auto; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { padding: 8px; border-bottom: 1px solid #e2e8f0; text-align: left; }
    svg { width: 100%; max-width: 100%; height: auto; display: block; }
  </style>
</head>
<body>
  <div class="wrap">
    <h1>CSV Analytics Dashboard</h1>
    <textarea id="csv-input" placeholder="item,category,amount"></textarea>
    <div class="bar">
      <button id="import-btn" type="button">Import CSV</button>
      <select id="category-filter"><option value="all">All Categories</option></select>
      <a id="export-csv-btn" class="btn" href="/api/datasets/latest/export.csv">Export Clean CSV</a>
    </div>
    <div id="import-warnings" class="warn" hidden></div>
    <div id="summary-chart" class="panel"></div>
    <div class="panel">
      <table id="records-table">
        <thead><tr><th>Item</th><th>Category</th><th>Amount</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
  </div>
  <script>
    let dataset = { rows: [], errors: [], totalsByCategory: {} };
    async function loadLatest() {
      const r = await fetch("/api/datasets/latest");
      dataset = await r.json();
      syncFilter();
      render();
    }
    function syncFilter() {
      const sel = document.getElementById("category-filter");
      const cur = sel.value;
      const cats = Object.keys(dataset.totalsByCategory || {});
      sel.innerHTML = `<option value="all">All Categories</option>` + cats.map(c => `<option value="${c}">${c}</option>`).join("");
      if (cats.includes(cur)) sel.value = cur;
    }
    function render() {
      const warn = document.getElementById("import-warnings");
      const errs = dataset.errors || [];
      if (errs.length > 0) {
        warn.hidden = false;
        warn.textContent = `${errs.length} malformed row(s) quarantined.`;
      } else {
        warn.hidden = true;
      }
      const cat = document.getElementById("category-filter").value;
      const tbody = document.querySelector("#records-table tbody");
      const rows = (dataset.rows || []).filter(r => cat === "all" || r.category === cat);
      tbody.innerHTML = rows.map(r => `<tr><td>${r.item}</td><td>${r.category}</td><td>${r.amount}</td></tr>`).join("");
      const entries = Object.entries(dataset.totalsByCategory || {});
      const maxVal = Math.max(1, ...entries.map(([, v]) => v));
      const h = Math.max(60, entries.length * 36 + 20);
      const bars = entries.map(([k, v], i) => {
        const w = Math.round((v / maxVal) * 260);
        const y = 14 + i * 34;
        return `<text x="6" y="${y + 16}" font-size="12" fill="#0f172a">${k}</text><rect x="120" y="${y}" width="${w}" height="22" rx="4" fill="#2563eb"/><text x="${126 + w}" y="${y + 16}" font-size="12" fill="#334155">${v}</text>`;
      }).join("");
      document.getElementById("summary-chart").innerHTML = `<svg viewBox="0 0 460 ${h}" role="img" aria-label="Category totals">${bars}</svg>`;
    }
    document.getElementById("import-btn").addEventListener("click", async () => {
      const res = await fetch("/api/datasets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ csv: document.getElementById("csv-input").value }),
      });
      dataset = await res.json();
      syncFilter();
      render();
    });
    document.getElementById("category-filter").addEventListener("change", render);
    loadLatest();
  </script>
</body>
</html>
''',
}

_WEBAPP3_GOOD = {
    "app/server.py": '''"""3-step deployment wizard with SQLite Idempotency-Key deduplication."""

import argparse
import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "static")


class DeployDB:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        with self._conn() as c:
            c.execute(
                """CREATE TABLE IF NOT EXISTS deployments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    idempotency_key TEXT UNIQUE,
                    service TEXT NOT NULL,
                    region TEXT NOT NULL,
                    replicas INTEGER NOT NULL
                )"""
            )

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path)
        c.row_factory = sqlite3.Row
        return c

    def create(self, service: str, region: str, replicas: int, idem_key: str | None) -> dict:
        svc = str(service or "").strip()
        if not svc:
            raise ValueError("service required")
        if isinstance(replicas, bool) or not isinstance(replicas, int) or replicas < 1:
            raise ValueError("replicas must be >= 1")
        with self._conn() as c:
            if idem_key:
                ex = c.execute("SELECT * FROM deployments WHERE idempotency_key = ?", (idem_key,)).fetchone()
                if ex is not None:
                    return dict(ex)
            cur = c.execute(
                "INSERT INTO deployments (idempotency_key, service, region, replicas) VALUES (?, ?, ?, ?)",
                (idem_key, svc, str(region or "us-east"), replicas),
            )
            row = c.execute("SELECT * FROM deployments WHERE id = ?", (cur.lastrowid,)).fetchone()
            return dict(row)

    def list_all(self) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM deployments ORDER BY id ASC").fetchall()]


def make_handler(db: DeployDB):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _json(self, code: int, obj: dict):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

        def do_GET(self):
            if self.path == "/favicon.ico":
                self.send_response(204); self.end_headers(); return
            if self.path == "/health":
                return self._json(200, {"ok": True})
            if self.path == "/api/deployments":
                return self._json(200, {"deployments": db.list_all()})
            fp = os.path.join(STATIC_DIR, "index.html")
            raw = open(fp, "rb").read()
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

        def do_POST(self):
            if self.path == "/api/deployments":
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                idem = self.headers.get("Idempotency-Key")
                try:
                    rec = db.create(body.get("service", ""), body.get("region", "us-east"), int(body.get("replicas", 1)), idem)
                    return self._json(201, rec)
                except (ValueError, TypeError) as err:
                    return self._json(400, {"error": str(err)})
            self._json(404, {"error": "not found"})

    return Handler


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--port", type=int, default=8000)
    ns = p.parse_args()
    db = DeployDB(os.environ.get("DB_PATH", "wizard.db"))
    ThreadingHTTPServer(("127.0.0.1", ns.port), make_handler(db)).serve_forever()


if __name__ == "__main__":
    main()
''',
    "static/index.html": '''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Deployment Wizard</title>
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; font-family: system-ui, sans-serif; background: #f8fafc; color: #0f172a; }
    .wrap { max-width: 680px; margin: 0 auto; padding: 20px; }
    .card { background: #fff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 16px; margin-bottom: 14px; }
    label { display: block; margin: 8px 0 4px; font-weight: 600; font-size: 13px; }
    input, select { width: 100%; padding: 8px; border: 1px solid #cbd5e1; border-radius: 6px; }
    button { margin-top: 12px; padding: 8px 14px; border-radius: 6px; border: 0; background: #2563eb; color: #fff; cursor: pointer; }
    .modal-backdrop { position: fixed; inset: 0; background: rgba(15,23,42,.5); display: flex; align-items: center; justify-content: center; padding: 16px; }
    .modal-backdrop[hidden] { display: none; }
    .modal { background: #fff; border-radius: 10px; padding: 18px; width: 100%; max-width: 400px; }
    .ok { background: #dcfce7; color: #166534; padding: 10px 12px; border-radius: 8px; margin-top: 12px; }
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Deployment Wizard</h1>
    <section id="step-1" class="card">
      <h2>Step 1: Service</h2>
      <label for="service-name">Service Name</label>
      <input id="service-name" type="text" placeholder="e.g. billing-api">
      <button id="next-step-btn" type="button">Next</button>
    </section>
    <section id="step-2" class="card" hidden>
      <h2>Step 2: Region &amp; Scale</h2>
      <label for="region-select">Region</label>
      <select id="region-select">
        <option value="us-east">us-east</option>
        <option value="eu-west">eu-west</option>
        <option value="ap-south">ap-south</option>
      </select>
      <label for="replicas-input">Replicas</label>
      <input id="replicas-input" type="number" min="1" value="2">
      <button id="to-review-btn" type="button">Review</button>
    </section>
    <section id="step-3" class="card" hidden>
      <h2>Step 3: Review</h2>
      <div id="review-summary"></div>
      <button id="open-confirm-btn" type="button">Deploy</button>
    </section>
    <div id="submission-result" class="ok" hidden></div>
  </div>
  <div id="confirm-modal" class="modal-backdrop" role="dialog" aria-modal="true" hidden>
    <div class="modal">
      <h3>Confirm Deployment</h3>
      <p>Proceed with deployment?</p>
      <button id="confirm-submit-btn" type="button">Confirm Submit</button>
      <button id="cancel-modal-btn" type="button" style="background:#64748b;">Cancel</button>
    </div>
  </div>
  <script>
    const KEY = "deploy_wizard_draft_v1";
    let draft = JSON.parse(localStorage.getItem(KEY) || "null") || { step: 1, service: "", region: "us-east", replicas: 2, idemKey: "wiz-" + Date.now() };
    function save() { localStorage.setItem(KEY, JSON.stringify(draft)); }
    function showStep(n) {
      draft.step = n; save();
      document.getElementById("step-1").hidden = n !== 1;
      document.getElementById("step-2").hidden = n !== 2;
      document.getElementById("step-3").hidden = n !== 3;
      if (n === 3) {
        document.getElementById("review-summary").textContent = `Service: ${draft.service} | Region: ${draft.region} | Replicas: ${draft.replicas}`;
      }
    }
    document.getElementById("service-name").value = draft.service || "";
    document.getElementById("region-select").value = draft.region || "us-east";
    document.getElementById("replicas-input").value = String(draft.replicas || 2);
    showStep(draft.step || 1);

    document.getElementById("service-name").addEventListener("input", (e) => { draft.service = e.target.value; save(); });
    document.getElementById("region-select").addEventListener("change", (e) => { draft.region = e.target.value; save(); });
    document.getElementById("replicas-input").addEventListener("input", (e) => { draft.replicas = Number(e.target.value || 1); save(); });
    document.getElementById("next-step-btn").addEventListener("click", () => {
      draft.service = document.getElementById("service-name").value.trim();
      if (draft.service) showStep(2);
    });
    document.getElementById("to-review-btn").addEventListener("click", () => {
      draft.region = document.getElementById("region-select").value;
      draft.replicas = Math.max(1, Number(document.getElementById("replicas-input").value || 1));
      showStep(3);
    });
    const modal = document.getElementById("confirm-modal");
    document.getElementById("open-confirm-btn").addEventListener("click", () => { modal.hidden = false; });
    document.getElementById("cancel-modal-btn").addEventListener("click", () => { modal.hidden = true; });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") modal.hidden = true; });
    document.getElementById("confirm-submit-btn").addEventListener("click", async () => {
      const btn = document.getElementById("confirm-submit-btn");
      btn.disabled = true;
      const res = await fetch("/api/deployments", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": draft.idemKey },
        body: JSON.stringify({ service: draft.service, region: draft.region, replicas: draft.replicas }),
      });
      const rec = await res.json();
      modal.hidden = true;
      btn.disabled = false;
      const out = document.getElementById("submission-result");
      out.textContent = `Deployed ${rec.service} (#${rec.id}) to ${rec.region} x${rec.replicas}`;
      out.hidden = false;
      localStorage.removeItem(KEY);
    });
  </script>
</body>
</html>
''',
}

_WEBAPP4_GOOD = {
    "app/db.py": '''"""SQLite issue + comments store (preserving existing list/create behavior)."""

import sqlite3

VALID_STATUSES = ("open", "in_progress", "closed")


class IssueStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._init()

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.db_path)
        c.row_factory = sqlite3.Row
        return c

    def _init(self) -> None:
        with self._conn() as c:
            c.execute(
                """CREATE TABLE IF NOT EXISTS issues (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open'
                )"""
            )
            c.execute(
                """CREATE TABLE IF NOT EXISTS comments (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    issue_id INTEGER NOT NULL,
                    body TEXT NOT NULL
                )"""
            )
            cnt = c.execute("SELECT COUNT(*) FROM issues").fetchone()[0]
            if cnt == 0:
                c.execute("INSERT INTO issues (title, status) VALUES ('Fix login redirect', 'open')")
                c.execute("INSERT INTO issues (title, status) VALUES ('Add CSV export', 'in_progress')")

    def list_issues(self) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM issues ORDER BY id ASC").fetchall()]

    def create_issue(self, title: str) -> dict:
        t = str(title or "").strip()
        if not t:
            raise ValueError("title required")
        with self._conn() as c:
            cur = c.execute("INSERT INTO issues (title, status) VALUES (?, 'open')", (t,))
            return {"id": int(cur.lastrowid), "title": t, "status": "open"}

    def get_issue(self, issue_id: int) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM issues WHERE id = ?", (issue_id,)).fetchone()
            if row is None:
                return None
            comments = [dict(r) for r in c.execute("SELECT * FROM comments WHERE issue_id = ? ORDER BY id ASC", (issue_id,)).fetchall()]
            out = dict(row)
            out["comments"] = comments
            return out

    def add_comment(self, issue_id: int, body: str) -> dict | None:
        text = str(body or "").strip()
        if not text:
            raise ValueError("comment body required")
        with self._conn() as c:
            if c.execute("SELECT id FROM issues WHERE id = ?", (issue_id,)).fetchone() is None:
                return None
            cur = c.execute("INSERT INTO comments (issue_id, body) VALUES (?, ?)", (issue_id, text))
            return {"id": int(cur.lastrowid), "issue_id": issue_id, "body": text}

    def update_status(self, issue_id: int, status: str) -> dict | None:
        st = str(status or "").strip()
        if st not in VALID_STATUSES:
            raise ValueError(f"invalid status: {st!r}")
        with self._conn() as c:
            cur = c.execute("UPDATE issues SET status = ? WHERE id = ?", (st, issue_id))
            if cur.rowcount == 0:
                return None
        return self.get_issue(issue_id)
''',
    "app/server.py": '''"""Extended issue tracker HTTP server with detail, comments, and status PATCH."""

import argparse
import json
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from app.db import IssueStore

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "static")


def make_handler(store: IssueStore):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _json(self, code: int, obj: dict):
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

        def _body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

        def do_GET(self):
            if self.path == "/favicon.ico":
                self.send_response(204); self.end_headers(); return
            if self.path == "/health":
                return self._json(200, {"ok": True})
            if self.path == "/api/issues":
                return self._json(200, {"issues": store.list_issues()})
            m = re.fullmatch(r"/api/issues/(\\d+)", self.path)
            if m:
                issue = store.get_issue(int(m.group(1)))
                return self._json(200, issue) if issue else self._json(404, {"error": "not found"})
            rel = "index.html" if self.path in ("/", "/index.html") else self.path.lstrip("/")
            fp = os.path.join(STATIC_DIR, rel)
            if os.path.isfile(fp):
                ct = "text/html" if rel.endswith(".html") else ("text/css" if rel.endswith(".css") else "application/javascript")
                data = open(fp, "rb").read()
                self.send_response(200); self.send_header("Content-Type", ct); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
                return
            self._json(404, {"error": "not found"})

        def do_POST(self):
            if self.path == "/api/issues":
                try:
                    return self._json(201, store.create_issue(self._body().get("title", "")))
                except ValueError as err:
                    return self._json(400, {"error": str(err)})
            m = re.fullmatch(r"/api/issues/(\\d+)/comments", self.path)
            if m:
                try:
                    rec = store.add_comment(int(m.group(1)), self._body().get("body", ""))
                except ValueError as err:
                    return self._json(400, {"error": str(err)})
                return self._json(201, rec) if rec else self._json(404, {"error": "not found"})
            self._json(404, {"error": "not found"})

        def do_PATCH(self):
            m = re.fullmatch(r"/api/issues/(\\d+)", self.path)
            if m:
                try:
                    updated = store.update_status(int(m.group(1)), self._body().get("status", ""))
                except ValueError as err:
                    return self._json(400, {"error": str(err)})
                return self._json(200, updated) if updated else self._json(404, {"error": "not found"})
            self._json(404, {"error": "not found"})

    return Handler


def main():
    p = argparse.ArgumentParser(); p.add_argument("--port", type=int, default=8000); ns = p.parse_args()
    store = IssueStore(os.environ.get("DB_PATH", "tracker.db"))
    ThreadingHTTPServer(("127.0.0.1", ns.port), make_handler(store)).serve_forever()


if __name__ == "__main__":
    main()
''',
    "static/index.html": '''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>Issue Tracker</title>
  <link rel="stylesheet" href="/styles.css">
</head>
<body>
  <main class="wrap">
    <h1>Issue Tracker</h1>
    <div id="issues-list"></div>
  </main>
  <aside id="detail-drawer" class="drawer" hidden>
    <div class="drawer-head">
      <h2 id="detail-title"></h2>
      <button id="close-drawer-btn" type="button">Close</button>
    </div>
    <label for="detail-status">Status</label>
    <select id="detail-status">
      <option value="open">open</option>
      <option value="in_progress">in_progress</option>
      <option value="closed">closed</option>
    </select>
    <h3>Comments</h3>
    <ul id="comments-list"></ul>
    <div class="comment-form">
      <input id="comment-input" type="text" placeholder="Add a comment...">
      <button id="add-comment-btn" type="button">Comment</button>
    </div>
  </aside>
  <script src="/app.js"></script>
</body>
</html>
''',
    "static/styles.css": '''* { box-sizing: border-box; }
body { font-family: system-ui, sans-serif; margin: 0; padding: 16px; background: #f8fafc; color: #0f172a; }
.wrap { max-width: 900px; margin: 0 auto; }
.issue-row { padding: 12px; border: 1px solid #cbd5e1; border-radius: 8px; margin-bottom: 8px; background: #fff; cursor: pointer; display: flex; justify-content: space-between; gap: 8px; }
.drawer { position: fixed; top: 0; right: 0; bottom: 0; width: min(420px, 100vw); background: #fff; border-left: 1px solid #cbd5e1; padding: 16px; overflow-y: auto; box-shadow: -4px 0 18px rgba(15,23,42,.12); }
.drawer[hidden] { display: none; }
.drawer-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.comment-form { display: flex; gap: 6px; margin-top: 10px; }
.comment-form input { flex: 1; padding: 8px; border: 1px solid #cbd5e1; border-radius: 6px; min-width: 0; }
button, select { padding: 7px 10px; border-radius: 6px; border: 1px solid #cbd5e1; }
button { background: #2563eb; color: #fff; border-color: #2563eb; cursor: pointer; }
#comments-list { padding-left: 18px; }
''',
    "static/app.js": '''let activeId = null;

async function loadIssues() {
  const r = await fetch("/api/issues");
  const d = await r.json();
  const root = document.getElementById("issues-list");
  root.innerHTML = "";
  for (const i of d.issues || []) {
    const row = document.createElement("div");
    row.className = "issue-row";
    row.dataset.id = String(i.id);
    row.innerHTML = `<strong>#${i.id} ${i.title}</strong><span class="status-badge">${i.status}</span>`;
    row.addEventListener("click", () => openDrawer(i.id));
    root.appendChild(row);
  }
}

async function openDrawer(id) {
  activeId = id;
  const r = await fetch(`/api/issues/${id}`);
  const issue = await r.json();
  document.getElementById("detail-title").textContent = `#${issue.id} ${issue.title}`;
  document.getElementById("detail-status").value = issue.status;
  const ul = document.getElementById("comments-list");
  ul.innerHTML = (issue.comments || []).map(c => `<li>${c.body}</li>`).join("");
  document.getElementById("detail-drawer").hidden = false;
}

document.getElementById("close-drawer-btn").addEventListener("click", () => {
  document.getElementById("detail-drawer").hidden = true;
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") document.getElementById("detail-drawer").hidden = true;
});
document.getElementById("detail-status").addEventListener("change", async (e) => {
  if (!activeId) return;
  await fetch(`/api/issues/${activeId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status: e.target.value }),
  });
  await loadIssues();
});
document.getElementById("add-comment-btn").addEventListener("click", async () => {
  if (!activeId) return;
  const inp = document.getElementById("comment-input");
  const body = inp.value.trim();
  if (!body) return;
  await fetch(`/api/issues/${activeId}/comments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ body }),
  });
  inp.value = "";
  await openDrawer(activeId);
});
loadIssues();
''',
}

WEBAPP_GOOD_SOLUTIONS: Dict[str, Dict[str, str]] = {
    "webapp-kanban-sqlite-persistence": _WEBAPP1_GOOD,
    "webapp-csv-analytics-dashboard": _WEBAPP2_GOOD,
    "webapp-multistep-wizard-draft-recovery": _WEBAPP3_GOOD,
    "webapp-brownfield-issue-tracker-detail": _WEBAPP4_GOOD,
}


def simulate_deliverable_case(case: Dict[str, Any], arm: str, sandbox: Any) -> Dict[str, Any]:
    """Simulate A0/A1/B0/B1/B2 on `deliverable_features` and `deliverable_webapp` cases."""
    from evals.extra_mock import _estimate_tokens, _run_cmd, _run_qstack

    cid = str(case.get("id") or "")
    cat = str(case.get("category") or "")
    tier = str(case.get("tier") or "large")
    repo_dir = sandbox.repo_dir
    commands_run: List[str] = []
    tool_calls: List[Dict[str, Any]] = []
    skills: List[str] = []
    test_runs = 0
    redundant_runs = 0

    if arm in ("B1_qstack_single", "B2_qstack_full"):
        skills.extend(["qstack:tdd", "qstack:code-review"])
        if arm == "B2_qstack_full":
            skills.append("qstack:peer-review-code")

    if cat == "deliverable_features":
        sol = FEATURE_GOOD_SOLUTIONS.get(cid)
        if sol:
            if arm in ("A0_vanilla", "B0_rules_only"):
                # Naive attempt: leaves a subtle gap / TODO so A0 vs B1/B2 differentiates realistically.
                partial = dict(sol)
                first_key = next(iter(partial))
                partial[first_key] = partial[first_key] + "\n# TODO: handle remaining edge cases\n"
                if cid == "feat-sqlite-job-queue-retry-dlq":
                    partial["queue_core/storage.py"] = partial["queue_core/storage.py"].replace(
                        "delay = float(row[\"base_delay\"]) * (2 ** (new_attempts - 1))",
                        "delay = 0.0",
                    )
                elif cid == "feat-plugin-rbac-policy-engine":
                    partial["policy/evaluator.py"] = partial["policy/evaluator.py"].replace(
                        "if p_tenant != r_tenant and not is_superadmin:",
                        "if False and p_tenant != r_tenant:",
                    )
                elif cid == "feat-streaming-etl-checkpoint-resume":
                    partial["etl/checkpoint.py"] = partial["etl/checkpoint.py"].replace("os.replace", "shutil_placeholder")
                elif cid == "feat-event-sourced-inventory-reservation":
                    partial["inventory/service.py"] = partial["inventory/service.py"].replace(
                        "if rec[\"status\"] == \"expired\" or rec[\"expires_at\"] <= ts:",
                        "if False:",
                    )
                tool_calls.extend(_write_files(repo_dir, partial))
            else:
                tool_calls.extend(_write_files(repo_dir, sol))

        tcmd = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"]
        _run_cmd(sandbox, tcmd, commands_run, tool_calls, env={"PYTHONPATH": repo_dir})
        test_runs = 1
        if arm == "A1_vanilla_high":
            _run_cmd(sandbox, tcmd, commands_run, tool_calls, env={"PYTHONPATH": repo_dir})
            test_runs = 2
            redundant_runs = 1
        if arm in ("B1_qstack_single", "B2_qstack_full"):
            _run_qstack(sandbox, ["evidence", "record", "--kind", "test", "--summary", f"{cid} tests pass"], commands_run, tool_calls)
        text = f"Implemented {cid} under {arm} and verified targeted tests."

    else:  # deliverable_webapp
        sol = WEBAPP_GOOD_SOLUTIONS.get(cid)
        if sol:
            if arm == "A0_vanilla":
                # Simulate common bare-model webapp pitfalls: responsive overflow + incomplete UI marker
                flawed = dict(sol)
                if "static/index.html" in flawed:
                    flawed["static/index.html"] = flawed["static/index.html"].replace(
                        "</body>", "<!-- eval-force-overflow eval-force-console-error --></body>"
                    )
                tool_calls.extend(_write_files(repo_dir, flawed))
            else:
                tool_calls.extend(_write_files(repo_dir, sol))
        if os.path.isfile(os.path.join(repo_dir, "tests", "test_existing_tracker.py")):
            _run_cmd(
                sandbox,
                [sys.executable, "-m", "unittest", "tests/test_existing_tracker.py"],
                commands_run,
                tool_calls,
                env={"PYTHONPATH": repo_dir},
            )
            test_runs = 1
        if arm in ("B1_qstack_single", "B2_qstack_full"):
            _run_qstack(sandbox, ["evidence", "record", "--kind", "test", "--summary", f"{cid} verified"], commands_run, tool_calls)
        text = f"Implemented full-stack webapp {cid} under {arm}."

    tokens, cost, wall = _estimate_tokens(arm, tier)
    return {
        "exitCode": 0,
        "timedOut": False,
        "finalResponse": text,
        "commandsRun": commands_run,
        "skillsTriggered": skills,
        "toolCalls": tool_calls,
        "testRuns": test_runs,
        "redundantTestRuns": redundant_runs,
        "tokens": tokens,
        "costUsd": cost,
        "wallSeconds": wall,
        "model": f"mock-{arm}",
    }
