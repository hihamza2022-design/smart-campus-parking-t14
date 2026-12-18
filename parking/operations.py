from dataclasses import asdict

from .models import (
    Fine,
    FineRule,
    OccupancyReading,
    ParkingSpace,
    ParkingZone,
    SettlementEvidence,
    Violation,
    field,
    money,
    number,
    require,
    vehicle_key,
)


class ParkingController:
    def zone(self, ctx, data):
        zone = field(data, "zone", 30)
        categories = [s.strip() for s in field(data, "categories").split(",")]
        require(zone not in ctx.state["zones"] and "," not in zone, "Invalid or duplicate zone.")
        require(set(categories) <= {"student", "staff", "visitor"}, "Invalid category.")
        ctx.state["zones"][zone] = categories
        return zone

    def space(self, ctx, data):
        key, zone = field(data, "space"), field(data, "zone")
        require(
            zone in ctx.state["zones"] and key not in ctx.state["spaces"],
            "Unknown zone or duplicate space.",
        )
        ctx.state["spaces"][key] = asdict(ParkingSpace(zone))
        return key

    def service(self, ctx, data):
        key = field(data, "space")
        row = ctx.get("spaces", key)
        require(data.get("mode") in ("offline", "restore"), "Invalid maintenance action.")
        row.update(offline=data["mode"] == "offline", state="unknown")
        return key

    def reading(self, ctx, data):
        key, event = field(data, "space"), field(data, "event")
        row = ctx.get("spaces", key)
        space = ParkingSpace(**row)
        if event in ctx.state["readings"]:
            return "Duplicate ignored"
        reading = OccupancyReading(event, key, field(data, "state"), number(data, "measured"), ctx.now)
        accepted = space.accept(reading.state, reading.measured, reading.received)
        if not accepted:
            return "Older or equal reading ignored"
        ctx.state["readings"][event] = asdict(reading)
        row.update(asdict(space))
        return key

    @staticmethod
    def summary(state, now):
        spaces = [ParkingSpace(**s) for s in state["spaces"].values()]
        return {
            zone: ParkingZone(zone, categories).summary(spaces, now)
            for zone, categories in state["zones"].items()
        }


class EnforcementController:
    def rule(self, ctx, data):
        amount, currency = money(data)
        code = field(data, "code")
        effective = number(data, "effective")
        require(
            not any(
                r["code"] == code and r["effective"] == effective for r in ctx.state["rules"].values()
            ),
            "Rule version already exists.",
        )
        ref = ctx.new_id("L")
        ctx.state["rules"][ref] = asdict(
            FineRule(code, field(data, "description"), effective, amount, currency)
        )
        for vid, row in ctx.state["violations"].items():
            if row["status"] == "deferred" and row["code"] == code:
                self.assess(ctx, vid, row)
        return ref

    def violation(self, ctx, data):
        key, occurred = vehicle_key(data), number(data, "occurred")
        require(occurred <= ctx.now, "Incident cannot be in the future.")
        ref = ctx.new_id("V")
        owner = ctx.state["vehicles"].get(key, {}).get("owner")
        incident = Violation(
            key,
            owner,
            occurred,
            field(data, "location"),
            field(data, "code"),
            field(data, "description"),
        )
        ctx.state["violations"][ref] = asdict(incident)
        return ref

    def assess(self, ctx, ref, row):
        versions = [
            (r["effective"], k, r) for k, r in ctx.state["rules"].items() if FineRule(**r).covers(row)
        ]
        if not versions:
            row.update(status="deferred", explanation="No rule at incident time")
            return "Deferred · no rule at incident time"
        _, version, rule = max(versions)
        fine = ctx.new_id("F")
        ctx.state["fines"][fine] = asdict(Fine(rule["amount"], rule["currency"], version))
        row.pop("explanation", None)
        row.update(status="confirmed", fine=fine)
        ctx.audit("assess", ref)
        return fine

    def review(self, ctx, data):
        ref, decision = field(data, "violation"), field(data, "decision")
        row = ctx.get("violations", ref)
        require(row["status"] != "cancelled", "Violation already cancelled.")
        reason = field(data, "reason")
        if decision == "cancel":
            ctx.close(row, "cancelled", reason)
            if row.get("fine"):
                fine = ctx.get("fines", row["fine"])
                if fine["status"] != "cancelled":
                    ctx.close(fine, "cancelled", reason)
            return ref
        require(
            decision == "confirm" and row["status"] == "recorded", "Already reviewed or invalid action."
        )
        row.update(reason=reason, by=ctx.actor, at=ctx.now)
        return self.assess(ctx, ref, row)

    def settle(self, ctx, data):
        fid, reference = field(data, "fine"), field(data, "reference", 40)
        row = ctx.get("fines", fid)
        date = number(data, "date")
        require(date <= ctx.now, "Payment date is in the future.")
        require(
            all(e["reference"] != reference for e in ctx.state["evidence"].values()),
            "Reference already used.",
        )
        fine = Fine(**row) if row["status"] == "unpaid" else None
        require(fine, "Fine is closed.")
        amount, currency = money(data)
        fine.settle(amount, currency, date)
        row.update(asdict(fine), closed=ctx.now)
        ctx.state["evidence"][fid] = asdict(
            SettlementEvidence(reference, amount, currency, date, ctx.actor, ctx.now)
        )
        return fid

    def cancel_fine(self, ctx, data):
        ref = field(data, "fine")
        row = ctx.get("fines", ref)
        require(row["status"] != "cancelled", "Already cancelled.")
        ctx.close(row, "cancelled", field(data, "reason"))
        return ref
