"""Authorize every operation inside the same transaction that applies it."""

import time
from dataclasses import asdict, fields

from .access import (
    EntryController,
    PermitController,
    VehicleController,
    VisitController,
)
from .models import (
    AuditEntry,
    ParkingSpace,
    Permit,
    TimePeriod,
    UserAccount,
    VehiclePermit,
    VisitorPermit,
    field,
    require,
)
from .operations import EnforcementController, ParkingController
from .store import ROLES, Repository


class AuditService:
    @staticmethod
    def append(state, entry):
        state["audit"].append(asdict(entry))


class Context:
    def __init__(self, state, actor, now, timer=False):
        self.state, self.actor, self.now = state, actor, now
        if timer:
            self.actor, self.role = "retention_timer", "system"
        else:
            user = state["users"].get(actor)
            require(user and user["enabled"], "Account disabled or unknown.")
            self.role = user["role"]

    def new_id(self, prefix):
        self.state["serial"] += 1
        return f"{prefix}{self.state['serial']:03d}"

    def get(self, table, key):
        row = self.state[table].get(key)
        require(row and not row.get("redacted"), "Record unavailable.")
        return row

    def audit(self, action, ref):
        AuditService.append(self.state, AuditEntry(self.actor, self.now, action, ref))

    def close(self, row, status, reason):
        if "reason" in row:
            row.setdefault("history", []).append({k: row[k] for k in ("status", "reason", "at", "by")})
        row.update(status=status, reason=reason, at=self.now, by=self.actor)
        if status != "suspended":
            row["closed"] = self.now

    @staticmethod
    def permit(row):
        cls = VisitorPermit if row["category"] == "visitor" else VehiclePermit
        return cls(**{f.name: row[f.name] for f in fields(Permit)})

    def live_links(self, key):
        pending = [
            r
            for r in self.state["requests"].values()
            if r["vehicle"] == key and r["status"] == "pending"
        ]
        active = [
            p
            for p in self.state["permits"].values()
            if p["vehicle"] == key and p["end"] > self.now and p["status"] != "cancelled"
        ]
        return pending + active

    def check_period(self, key, period):
        for row in self.state["permits"].values():
            if row["vehicle"] == key:
                require(not self.permit(row).reserves(period, self.now), "Conflicting permit period.")


class AdminController:
    def account(self, ctx, data):
        name, mode = field(data, "user"), field(data, "mode")
        user = ctx.get("users", name)
        require(name != ctx.actor, "You cannot change your own access.")
        account = UserAccount(**user)
        account.change_access(mode, field(data, "role") if mode == "assign" else None, ROLES)
        user.update(asdict(account))
        ctx.audit(mode + "_" + user["role"], name)
        return name

    def redact(self, ctx, data):
        cutoff = ctx.now - 90 * 86400
        state = ctx.state
        matured = set()
        for pid, permit in state["permits"].items():
            closure = min(permit["end"], permit.get("closed", permit["end"]))
            if permit["category"] == "visitor":
                request = state["requests"][permit["request"]]
                closure = max(closure, request.get("closed", closure))
            if closure <= cutoff:
                matured.update((pid, permit["request"]))
        for rid, row in state["requests"].items():
            if row.get("closed", ctx.now) <= cutoff and not row.get("permit"):
                matured.add(rid)
        for vid, row in state["violations"].items():
            fid = row.get("fine")
            fine = state["fines"].get(fid, {})
            closure = max(row.get("closed", 0), fine.get("closed", 0))
            if 0 < closure <= cutoff:
                matured.add(vid)
                if fid:
                    matured.add(fid)
                    evidence = state["evidence"].pop(fid, None)
                    if evidence:
                        facts = {k: evidence[k] for k in ("amount", "currency", "date")}
                        state.setdefault("anonymous_payments", []).append(facts)
        count = 0
        for table in ("permits", "requests", "violations", "fines"):
            for key, row in state[table].items():
                if key not in matured or row.get("redacted"):
                    continue
                for attribute in (
                    "visitor",
                    "holder",
                    "vehicle",
                    "owner",
                    "reason",
                    "by",
                    "description",
                    "location",
                ):
                    if attribute in row:
                        row[attribute] = ""
                row.pop("history", None)
                row["redacted"] = True
                count += 1
        for event in state["audit"]:
            independent = event["action"] not in {
                "request",
                "visit",
                "decide",
                "issue",
                "status",
                "cancel_visit",
                "revoke_visit",
                "archive_cancelled",
                "archive_rejected",
                "violation",
                "review",
                "assess",
                "settle",
                "cancel_fine",
            }
            if event["record"] in matured or (independent and event["time"] <= cutoff):
                event.update(actor="redacted", record="redacted")
        for row in state.get("archives", []):
            if row["archived"] <= cutoff:
                for key in ("owner", "key", "reason"):
                    row.pop(key, None)
        return f"{count} records redacted"


class ParkingApp:
    def __init__(self, store: Repository, clock=time.time):
        self.store, self.clock = store, clock
        cars, permits, zones = VehicleController(), PermitController(), ParkingController()
        fines, entry, admin = EnforcementController(), EntryController(), AdminController()
        visits = VisitController(permits)
        self.admin = admin
        self.actions = {
            "register": (cars.register, ["driver"]),
            "change_vehicle": (cars.change_vehicle, ["driver", "permits"]),
            "request": (permits.request, ["driver"]),
            "visit": (visits.visit, ["host"]),
            "decide": (permits.decide, ["permits"]),
            "status": (permits.status, ["permits"]),
            "cancel_visit": (visits.cancel_visit, ["host", "permits"]),
            "zone": (zones.zone, ["permits"]),
            "space": (zones.space, ["permits"]),
            "service": (zones.service, ["permits"]),
            "reading": (zones.reading, ["sensor"]),
            "rule": (fines.rule, ["permits"]),
            "violation": (fines.violation, ["officer"]),
            "review": (fines.review, ["officer"]),
            "settle": (fines.settle, ["finance"]),
            "cancel_fine": (fines.cancel_fine, ["management"]),
            "verify": (entry.verify, ["security"]),
            "execution": (entry.execution, ["security"]),
            "account": (admin.account, ["admin"]),
            "redact": (admin.redact, ["admin"]),
        }

    def execute(self, actor, action, data=None, revision=None):
        require(action == "view" or action in self.actions, "Unknown action.")
        with self.store.transaction(action != "view") as state:
            ctx = Context(state, actor, int(self.clock()))
            if revision is not None:
                require(
                    revision == state["users"][actor].get("revision", 0),
                    "Access changed. Sign in again.",
                )
            if action == "view":
                return self.view(ctx)
            handler, roles = self.actions[action]
            require(ctx.role in roles, "Permission denied.")
            result = handler(ctx, data or {})
            ref = (data or {}).get("violation") if action == "review" else result
            if action == "verify":
                ref = result.split(" · ")[0]
            if action != "account":  # account() already records the operation and new role
                ctx.audit(action, ref)
            return result

    def retention_tick(self):
        with self.store.transaction(True) as state:
            # Only the internal timer can use this service identity.
            ctx = Context(state, "retention_timer", int(self.clock()), timer=True)
            result = self.admin.redact(ctx, {})
            if result != "0 records redacted":
                ctx.audit("redact", result)

    def view(self, ctx):
        state, role = ctx.state, ctx.role
        result = {
            "notice": "A permit reserves no space.",
            "user": ctx.actor,
            "role": role,
            "now": ctx.now,
            "zones": ParkingController.summary(state, ctx.now),
            "actions": [name for name, (_, roles) in self.actions.items() if role in roles],
        }
        if role in ("driver", "permits"):
            result["vehicles"] = {
                k: r
                for k, r in state["vehicles"].items()
                if role == "permits" or r["owner"] == ctx.actor
            }
        if role in ("driver", "host", "permits"):
            for table in ("requests", "permits"):
                result[table] = {
                    k: dict(r, validity=TimePeriod(r["start"], r["end"]).status(ctx.now))
                    for k, r in state[table].items()
                    if not r.get("redacted") and (r["holder"] == ctx.actor or role == "permits")
                }
            for row in result["permits"].values():
                row["holder"] = ctx.permit(row).get_holder_name()
        if role in ("permits", "sensor"):
            result["spaces"] = {
                k: dict(row, state=ParkingSpace(**row).effective(ctx.now))
                for k, row in state["spaces"].items()
            }
        if role in ("permits", "officer"):
            result["rules"] = state["rules"]
        if role in ("driver", "officer"):
            result["violations"] = {}
            for key, row in state["violations"].items():
                if row.get("redacted") or (role == "driver" and row["owner"] != ctx.actor):
                    continue
                fine = state["fines"].get(row.get("fine"), {})
                result["violations"][key] = dict(
                    row,
                    amount=fine.get("amount"),
                    currency=fine.get("currency"),
                    payment=fine.get("status"),
                    paid_on=fine.get("paid_on"),
                )
        if role in ("finance", "management"):
            result["fines"] = {k: r for k, r in state["fines"].items() if not r.get("redacted")}
        if role == "finance":
            result["evidence"] = state["evidence"]
        if role == "security":
            result["checks"] = state["checks"]
        if role == "admin":
            result["users"] = {
                k: {"role": r["role"], "enabled": r["enabled"]} for k, r in state["users"].items()
            }
            result["audit"] = list(reversed(state["audit"]))
        return result
