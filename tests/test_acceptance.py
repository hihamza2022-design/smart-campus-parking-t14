"""Phase 2, section 10. Each case starts from the same clean SQLite database."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from threading import Barrier

from parking.controller import ParkingApp
from parking.models import RuleError
from parking.store import SQLiteStore

DAY = 86400


def at(month, day, hour=8):
    return int(datetime(2026, month, day, hour, tzinfo=timezone.utc).timestamp())


JANUARY = at(1, 1)


class Acceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        cls.seed = Path(cls.folder.name) / "clean.sqlite"
        SQLiteStore(cls.seed)

    def setUp(self):
        self.now = at(1, 10, 10)
        self.db = SQLiteStore(copyfile(self.seed, self.seed.with_name("case.sqlite")))
        self.app = ParkingApp(self.db, lambda: self.now)

    def do(self, actor, action="view", **values):
        return self.app.execute(actor, action, values)

    def register(self):
        return self.do("driver", "register", plate="12345", region="JO", kind="car")

    def request(self, start=None, end=None):
        return self.do(
            "driver",
            "request",
            vehicle="JO/12345",
            category="student",
            zones="North",
            start=start or self.now,
            end=end or self.now + 3600,
        )

    def visit(self, name="Guest", plate="555"):
        return self.do(
            "host",
            "visit",
            visitor=name,
            plate=plate,
            region="JO",
            zones="North",
            start=self.now,
            end=self.now + 3600,
        )

    def approve(self, request):
        return self.do("permits", "decide", request=request, decision="approve", reason="Eligible")

    def change(self, permit, status):
        return self.do("permits", "status", permit=permit, status=status, reason="Review")

    def gate(self, zone="North", plate="12345", outage=False):
        return self.do("security", "verify", gate=zone, plate=plate, region="JO", outage=outage)

    def read(self, space, age=0, state="available", event=None):
        return self.do(
            "sensor",
            "reading",
            space=space,
            state=state,
            measured=self.now - age,
            event=event or f"{space}-{self.now}-{age}",
        )

    def rule(self, amount="10", effective=JANUARY, code="NP"):
        return self.do(
            "permits",
            "rule",
            code=code,
            description="Restricted parking",
            effective=effective,
            amount=amount,
            currency="JOD",
        )

    def report(self, plate="12345", location="North", code="NP"):
        return self.do(
            "officer",
            "violation",
            plate=plate,
            region="JO",
            location=location,
            code=code,
            occurred=self.now,
            description="No parking",
        )

    def review(self, case, decision="confirm"):
        return self.do("officer", "review", violation=case, decision=decision, reason="Evidence checked")

    def pay(self, fine, value="10", unit="JOD", user="finance"):
        return self.do(
            user, "settle", fine=fine, reference="X1", date=self.now, amount=value, currency=unit
        )

    def test_AT01_vehicle_identity_and_atomic_archive(self):
        car = self.register()
        with self.assertRaisesRegex(RuleError, "already registered"):
            self.register()
        with self.assertRaisesRegex(RuleError, "plate"):
            self.do("driver", "register", plate="", region="JO", kind="car")
        with self.assertRaises(RuleError):
            self.do(
                "driver2",
                "change_vehicle",
                vehicle=car,
                mode="edit",
                plate="99",
                region="JO",
                kind="car",
            )
        self.assertEqual(len(self.do("driver")["vehicles"]), 1)
        pending = self.request()
        permit = self.approve(self.request(self.now + DAY, self.now + 2 * DAY))
        self.do("driver", "change_vehicle", vehicle=car, mode="archive", reason="Sold")
        with self.db.transaction() as s:
            self.assertEqual(s["archives"][0]["key"], car)
            self.assertNotIn(car, s["vehicles"])
            for row, status in [
                (s["requests"][pending], "rejected"),
                (s["permits"][permit], "cancelled"),
            ]:
                self.assertEqual(
                    (row["status"], row["reason"], row["by"], row["at"]),
                    (status, "Sold", "driver", self.now),
                )

    def test_AT02_overlap_adjacency_and_period_validation(self):
        self.register()
        self.approve(self.request(at(2, 1), at(3, 1)))
        with self.assertRaises(RuleError):
            self.request(at(2, 15), at(3, 15))
        for _ in range(2):
            ref = self.request(at(3, 1), at(4, 1))
            self.assertEqual(self.do("driver")["requests"][ref]["status"], "pending")
        with self.assertRaises(RuleError):
            self.request(at(4, 1), at(3, 1))

    def test_AT03_concurrent_approval_and_retries(self):
        self.register()
        requests = [self.request(), self.request()]
        ready = Barrier(2)

        def compete(ref):
            ready.wait(timeout=5)
            try:
                return self.approve(ref)
            except RuleError as exc:
                return str(exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(compete, requests))
        self.assertEqual(results.count("Conflicting permit period."), 1)
        data = self.do("driver")
        self.assertEqual(len(data["permits"]), 1)
        permit = next(iter(data["permits"].values()))
        winner = permit["request"]
        decision = data["requests"][winner]
        self.assertEqual(
            (decision["by"], decision["reason"], decision["at"]), ("permits", "Eligible", self.now)
        )
        self.assertEqual(sorted(r["status"] for r in data["requests"].values()), ["approved", "pending"])
        for vote in ("approve", "reject"):
            with self.assertRaises(RuleError):
                self.do("permits", "decide", request=winner, decision=vote, reason="Retry")
        self.assertEqual(len(self.do("permits")["permits"]), 1)

    def test_AT04_suspension_holds_cancellation_releases(self):
        self.register()
        pid = self.approve(self.request())
        self.change(pid, "suspended")
        self.assertIn("DENY", self.gate())
        with self.assertRaises(RuleError):
            self.request()
        self.change(pid, "cancelled")
        self.assertIn("DENY", self.gate())
        self.assertTrue(self.request().startswith("R"))
        self.assertEqual(self.do("driver")["permits"][pid]["at"], self.now)

    def test_AT05_permit_privacy_and_time_status(self):
        self.register()
        future = self.approve(self.request(self.now + DAY, self.now + 2 * DAY))
        self.assertIn("DENY", self.gate())
        current = self.approve(self.request())
        self.change(current, "suspended")
        visitor = self.approve(self.visit())
        own = self.do("driver")["permits"]
        self.assertEqual(own[future]["validity"], "future")
        self.assertEqual((own[current]["validity"], own[current]["status"]), ("current", "suspended"))
        self.assertNotIn(visitor, own)
        self.assertIn(visitor, self.do("host")["permits"])
        self.assertFalse(self.do("host2")["permits"])
        self.assertFalse(self.do("driver2")["permits"])

    def test_AT06_unique_space_and_maintenance(self):
        self.do("permits", "zone", zone="Z1", categories="staff")
        for key in ("Z1-1", "Z1-2"):
            self.do("permits", "space", space=key, zone="Z1")
            self.read(key)
        with self.assertRaises(RuleError):
            self.do("permits", "space", space="Z1-1", zone="North")
        self.assertEqual(self.do("driver")["zones"]["Z1"]["available"], 2)
        self.do("permits", "service", space="Z1-2", mode="offline")
        self.assertEqual(self.do("driver")["zones"]["Z1"]["available"], 1)
        self.assertEqual(self.do("admin")["audit"][0]["action"], "service")
        self.do("permits", "service", space="Z1-2", mode="restore")
        self.assertEqual(self.do("driver")["zones"]["Z1"]["unknown"], 1)

    def boundary(self):
        for space in ("O1", "U1", "OFF"):
            self.do("permits", "space", space=space, zone="North")
        self.do("permits", "service", space="OFF", mode="offline")
        self.read("N1", 60, event="sample")
        self.read("N2")
        self.read("O1", 2, "occupied")
        self.read("U1", 61)

    def test_AT07_stale_duplicate_future_and_full(self):
        self.boundary()
        self.assertIn("Duplicate", self.read("N1", 0, "occupied", "sample"))
        self.assertIn("ignored", self.read("N1", 61))
        with self.assertRaises(RuleError):
            self.read("N1", -1)
        for available, unknown in ((2, 1), (1, 2)):
            z = self.do("driver")["zones"]["North"]
            self.assertEqual(
                (z["available"], z["unknown"], z["status"]), (available, unknown, "incomplete")
            )
            self.now += 1
        for space in ("N1", "N2", "O1", "U1"):
            self.read(space, state="occupied")
        z = self.do("driver")["zones"]["North"]
        self.assertEqual((z["available"], z["unknown"], z["status"]), (0, 0, "full"))

    def test_AT08_availability_view(self):
        self.boundary()
        view = self.do("driver")
        z = view["zones"]["North"]
        self.assertEqual(
            (z["latest"], z["available"], z["unknown"], z["status"]), (self.now, 2, 1, "incomplete")
        )
        self.assertIn("reserves no space", view["notice"])
        self.assertNotIn("waiting", z)

    def test_AT09_host_cancellation(self):
        req = self.visit()
        self.assertEqual(self.do("host")["requests"][req]["status"], "pending")
        with self.assertRaises(RuleError):
            self.visit(name="")
        pid = self.approve(req)
        with self.assertRaises(RuleError):
            self.do("host2", "cancel_visit", request=req, reason="Changed")
        self.do("host", "cancel_visit", request=req, reason="Changed")
        self.assertEqual(self.do("host")["permits"][pid]["status"], "cancelled")
        self.assertIn("DENY", self.gate(plate="555"))
        ended = self.visit()
        self.approve(ended)
        self.now += 3600
        with self.assertRaises(RuleError):
            self.do("host", "cancel_visit", request=ended, reason="Late")

    def test_AT10_visit_decisions(self):
        users = self.do("admin")["users"]
        a, b = self.visit(), self.visit("Other", "777")
        pid = self.approve(a)
        self.do("permits", "decide", request=b, decision="reject", reason="Wrong date")
        view = self.do("host")
        self.assertEqual(list(view["permits"]), [pid])
        self.assertEqual(view["permits"][pid]["zones"], ["North"])
        self.assertEqual(view["permits"][pid]["validity"], "current")
        self.assertEqual(view["requests"][b]["reason"], "Wrong date")
        self.assertNotIn("permit", view["requests"][b])
        self.assertIn("ALLOW", self.gate(plate="555"))
        self.assertEqual(users, self.do("admin")["users"])

    def test_AT11_rules_and_unregistered_plate(self):
        self.rule()
        self.rule("15", at(3, 1))
        with self.assertRaises(RuleError):
            self.rule("-5", at(4, 1))
        self.assertEqual(len(self.do("officer")["rules"]), 2)
        case = self.report()
        with self.assertRaisesRegex(RuleError, "location"):
            self.report(location="")
        self.review(case, "cancel")
        row = self.do("officer")["violations"][case]
        self.assertIsNone(row["owner"])
        self.assertEqual(
            (row["by"], row["at"], row["reason"]), ("officer", self.now, "Evidence checked")
        )

    def test_AT12_incident_version_defer_privacy_cancel(self):
        self.register()
        old = self.rule()
        self.rule("15", at(3, 1))
        self.now = at(2, 15)
        case = self.report()
        self.now = at(4, 1)
        fid = self.review(case)
        with self.assertRaises(RuleError):
            self.review(case)
        fine = self.do("finance")["fines"][fid]
        self.assertEqual((fine["amount"], fine["version"], fine["status"]), ("10.00", old, "unpaid"))
        other = self.report(code="ACCESS")
        self.assertIn("Deferred", self.review(other))
        self.assertEqual(len(self.do("finance")["fines"]), 1)
        self.assertEqual(self.do("driver")["violations"][case]["fine"], fid)
        self.assertFalse(self.do("driver2")["violations"])
        self.review(case, "cancel")
        self.assertEqual(self.do("finance")["fines"][fid]["status"], "cancelled")
        self.rule(code="ACCESS")
        self.assertEqual(len(self.do("finance")["fines"]), 2)

    def test_AT13_settlement_uniqueness_and_evidence(self):
        self.rule()
        fid, second = self.review(self.report()), self.review(self.report())
        for actor, amount, currency in (
            ("driver", "10", "JOD"),
            ("finance", "9", "JOD"),
            ("finance", "10", "USD"),
        ):
            with self.assertRaises(RuleError):
                self.pay(fid, amount, currency, actor)
        self.assertFalse(self.do("finance")["evidence"])
        self.pay(fid)
        self.assertEqual(self.do("finance")["fines"][fid]["status"], "paid")
        with self.assertRaises(RuleError):
            self.pay(second)
        self.do("management", "cancel_fine", fine=fid, reason="Waiver")
        self.assertEqual(self.do("finance")["evidence"][fid]["reference"], "X1")
        for actor in ("management", "admin", "officer", "driver"):
            self.assertNotIn("evidence", self.do(actor))

    def test_AT14_gate_instants_outage_and_execution(self):
        self.register()
        start = self.now
        pid = self.approve(self.request())
        for offset, expected in ((-1, "DENY"), (0, "ALLOW"), (3599, "ALLOW"), (3600, "DENY")):
            self.now = start + offset
            response = self.gate()
            self.assertIn(expected, response)
            if offset == 0:
                ref = response.split()[0]
                self.assertEqual(self.do("security")["checks"][ref]["execution"], "unconfirmed")
                for _ in range(2):
                    self.do("security", "execution", operation=ref, event="E1", execution="opened")
                self.assertEqual(self.do("security")["checks"][ref]["execution"], "opened")
                with self.db.transaction() as s:
                    self.assertEqual(s["events"], {"E1": ref})
        self.now = start + 1
        self.assertIn("DENY", self.gate("South"))
        self.assertIn("DENY", self.gate(plate="999"))
        self.change(pid, "suspended")
        self.assertIn("DENY", self.gate())
        result = self.gate(outage=True)
        self.assertIn("UNAVAILABLE", result)
        op = result.split()[0]
        check = self.do("security")["checks"][op]
        self.assertEqual((check["gate"], check["time"]), ("North", self.now))
        with self.assertRaises(RuleError):
            self.do("security", "execution", operation=op, event="E2", execution="opened")

    def test_AT15_roles_audit_and_retention(self):
        self.do("admin", "account", user="driver", mode="disable")
        self.do("admin", "account", user="host2", mode="assign", role="finance")
        event = self.do("admin")["audit"][0]
        self.assertEqual(
            (event["actor"], event["time"], event["action"]), ("admin", self.now, "assign_finance")
        )
        with self.assertRaises(RuleError):
            self.register()
        with self.assertRaises(RuleError):
            self.do("driver2", "account", user="driver2", mode="assign", role="admin")
        self.rule()
        closed, opened = self.review(self.report()), self.review(self.report())
        self.pay(closed)
        event = self.do("admin")["audit"][0]
        self.assertEqual(
            event,
            {
                "action": "settle",
                "record": closed,
                "actor": "finance",
                "time": self.now,
                "outcome": "success",
            },
        )
        for action in ("edit_audit", "delete_audit"):
            with self.assertRaises(RuleError):
                self.do("admin", action)
        self.now += 90 * DAY - 1
        self.do("admin", "redact")
        self.assertIn(closed, self.do("finance")["evidence"])
        self.now += 1
        self.do("admin", "redact")
        view = self.do("finance")
        self.assertNotIn(closed, view["evidence"])
        self.assertEqual(list(view["fines"]), [opened])
        log = self.do("admin")["audit"]
        self.assertEqual(log[0]["action"], "redact")
        self.assertEqual(next(r for r in log if r["action"] == "settle")["actor"], "redacted")
