"""Vehicle registration, permit decisions, visitor access and the gate adapter."""

from dataclasses import asdict

from .models import (
    Gate,
    GateVerification,
    PermitRequest,
    TimePeriod,
    Vehicle,
    VisitRequest,
    field,
    number,
    require,
    vehicle_key,
)


class VehicleController:
    def register(self, ctx, data):
        key = vehicle_key(data)
        cars = ctx.state["vehicles"]
        require(key not in cars, "This plate and jurisdiction are already registered.")
        require(not ctx.live_links(key), "A visitor request or permit still uses this plate.")
        cars[key] = asdict(Vehicle(key, ctx.actor, field(data, "kind", 30)))
        return key

    def change_vehicle(self, ctx, data):
        key = field(data, "vehicle")
        cars = ctx.state["vehicles"]
        car = cars.get(key)
        require(
            car and car["active"] and (ctx.role == "permits" or car["owner"] == ctx.actor),
            "Vehicle unavailable or permission denied.",
        )
        if data.get("mode") == "edit":
            new = vehicle_key(data)
            require(
                new == key or (new not in cars and not ctx.live_links(new)), "Duplicate vehicle key."
            )
            car["kind"] = field(data, "kind", 30)
            if new != key:
                for record in ctx.live_links(key):
                    record["vehicle"] = new
                for permit in ctx.state["permits"].values():
                    if (
                        permit["vehicle"] == new
                        and permit["end"] > ctx.now
                        and permit["status"] != "cancelled"
                    ):
                        ctx.state["requests"][permit["request"]]["vehicle"] = new
                cars[new] = cars.pop(key)
                car["key"] = new
            return new
        require(data.get("mode") == "archive", "Choose edit or archive.")
        reason = field(data, "reason")
        car["active"] = False
        ctx.state.setdefault("archives", []).append(dict(car, archived=ctx.now, reason=reason))
        del cars[key]
        for group, status in (("requests", "rejected"), ("permits", "cancelled")):
            for ref, item in ctx.state[group].items():
                if item["vehicle"] != key:
                    continue
                if item["status"] == "pending" or (
                    item["status"] in ("approved", "suspended")
                    and item["end"] > ctx.now
                    and group == "permits"
                ):
                    ctx.close(item, status, reason)
                    ctx.audit("archive_" + status, ref)
        return key


class PermitController:
    def request(self, ctx, data):
        return self.submit(ctx, data, False)

    def submit(self, ctx, data, visiting):
        start, end = number(data, "start"), number(data, "end")
        period = TimePeriod(start, end)
        require(end > ctx.now, "Choose an end time in the future.")
        category = "visitor" if visiting else field(data, "category")
        require(visiting or category in ("student", "staff"), "Invalid permit category.")
        zones = list(dict.fromkeys(z.strip() for z in field(data, "zones").split(",")))
        require(
            all(category in ctx.state["zones"].get(z, []) for z in zones), "Zone or category ineligible."
        )
        key = vehicle_key(data) if visiting else field(data, "vehicle")
        cls = VisitRequest if visiting else PermitRequest
        req = cls(
            key, ctx.actor, category, zones, start, end, field(data, "visitor") if visiting else ""
        )
        req.validate_holder(ctx.state["vehicles"])
        ctx.check_period(key, period)
        ref = ctx.new_id("R")
        ctx.state["requests"][ref] = asdict(req)
        return ref

    def decide(self, ctx, data):
        ref, reason = field(data, "request"), field(data, "reason")
        row = ctx.get("requests", ref)
        require(row["status"] == "pending", "Request already decided.")
        if data.get("decision") == "reject":
            ctx.close(row, "rejected", reason)
            return ref
        require(data.get("decision") == "approve", "Choose approve or reject.")
        cls = VisitRequest if row["category"] == "visitor" else PermitRequest
        permit = cls(**row).issue(ref, ctx.state["vehicles"])
        require(permit.end > ctx.now, "Request has expired.")
        ctx.check_period(permit.vehicle, permit.period)
        pid = ctx.new_id("P")
        ctx.state["permits"][pid] = asdict(permit)
        row.update(status="approved", permit=pid, by=ctx.actor, at=ctx.now, reason=reason)
        ctx.audit("issue", pid)
        return pid

    def status(self, ctx, data):
        pid, status = field(data, "permit"), field(data, "status")
        row = ctx.get("permits", pid)
        require(
            status in ("suspended", "cancelled") and row["end"] > ctx.now,
            "Invalid status or expired permit.",
        )
        require(
            row["status"] == "approved" or (row["status"] == "suspended" and status == "cancelled"),
            "Invalid permit transition.",
        )
        ctx.close(row, status, field(data, "reason"))
        return pid


class VisitController:
    def __init__(self, permits):
        self.permits = permits

    def visit(self, ctx, data):
        return self.permits.submit(ctx, data, True)

    def cancel_visit(self, ctx, data):
        ref, reason = field(data, "request"), field(data, "reason")
        row = ctx.get("requests", ref)
        require(
            row["category"] == "visitor" and (row["holder"] == ctx.actor or ctx.role == "permits"),
            "Only the host or permit administrator may cancel.",
        )
        require(
            row["end"] > ctx.now and row["status"] in ("pending", "approved"), "Visit already closed."
        )
        if row.get("permit"):
            permit = ctx.get("permits", row["permit"])
            if permit["status"] != "cancelled":
                ctx.close(permit, "cancelled", reason)
                ctx.audit("revoke_visit", row["permit"])
        ctx.close(row, "cancelled", reason)
        return ref


class EntryController:
    def verify(self, ctx, data):
        zone = field(data, "gate")
        require(zone in ctx.state["zones"], "Unknown gate.")
        gate = Gate(zone, ctx.state["zones"][zone])
        key = vehicle_key(data)
        result, reason = "deny", "No valid permit for this vehicle and zone"
        require(type(data.get("outage", False)) is bool, "Invalid verification state.")
        if data.get("outage") is True:
            result, reason = "unavailable", "Refer to security. Withhold automatic opening."
        else:
            for row in ctx.state["permits"].values():
                if row["vehicle"] != key or row["status"] != "approved":
                    continue
                permit = ctx.permit(row)
                if permit.category != "visitor" and key not in ctx.state["vehicles"]:
                    continue
                if gate.accepts(permit, ctx.now):
                    result, reason = "allow", "Active permit for this zone"
                    break
        ref = ctx.new_id("G")
        ctx.state["checks"][ref] = asdict(GateVerification(zone, result, reason, ctx.now))
        return ref + " · " + result.upper() + " · " + reason

    def execution(self, ctx, data):
        ref, event = field(data, "operation"), field(data, "event")
        check = ctx.get("checks", ref)
        status = field(data, "execution")
        require(status in ("opened", "closed", "failed"), "Unknown execution result.")
        if event in ctx.state["events"]:
            require(
                ctx.state["events"][event] == ref and check["execution"] == status, "Event conflict."
            )
            return ref
        require("executed" not in check, "An outcome was already recorded.")
        verification = GateVerification(**check)
        verification.record(status)
        check.update(asdict(verification), executed=ctx.now)
        ctx.state["events"][event] = ref
        return ref
