"""Domain objects. All instants are UTC epoch seconds, intervals are [start, end)."""

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


class RuleError(ValueError):
    """A constraint that the user can correct."""


def require(condition, message):
    if not condition:
        raise RuleError(message)


def field(data, name, limit=90):
    value = data.get(name)
    require(
        isinstance(value, str) and 0 < len(value.strip()) <= limit,
        f"Enter a valid {name.replace('_', ' ')} (up to {limit} characters).",
    )
    return value.strip()


def number(data, name):
    value = data.get(name)
    require(type(value) is int and 0 <= value <= 4102444800, f"Invalid {name}.")
    return value


def money(data):
    try:
        amount = Decimal(field(data, "amount", 15))
        require(
            amount.is_finite()
            and 0 <= amount <= 99999999
            and amount == amount.quantize(Decimal("0.01")),
            "Use a nonnegative amount with at most two decimals.",
        )
    except InvalidOperation:
        raise RuleError("Invalid amount.") from None
    currency = field(data, "currency", 3).upper()
    require(re.fullmatch("[A-Z]{3}", currency), "Use a three-letter currency.")
    return format(amount, ".2f"), currency


def vehicle_key(data):
    plate = "".join(field(data, "plate", 16).upper().split())
    region = field(data, "region", 12).upper()
    require(plate.replace("-", "").isalnum() and region.isalnum(), "Invalid plate or jurisdiction.")
    return region + "/" + plate


@dataclass(frozen=True)
class TimePeriod:
    start: int
    end: int

    def __post_init__(self):
        require(self.start < self.end, "End must be after start.")

    def overlaps(self, other):
        return self.start < other.end and other.start < self.end

    def status(self, now):
        if now < self.start:
            return "future"
        return "current" if now < self.end else "expired"


@dataclass
class Vehicle:
    key: str
    owner: str
    kind: str
    active: bool = True


@dataclass
class Permit(ABC):
    vehicle: str
    holder: str
    category: str
    zones: list
    start: int
    end: int
    request: str
    status: str = "approved"

    @abstractmethod
    def get_holder_name(self):
        """Display the account responsible for this permit."""

    @property
    def period(self):
        return TimePeriod(self.start, self.end)

    def reserves(self, period, now):
        return self.status != "cancelled" and self.end > now and self.period.overlaps(period)

    def valid_for(self, zone, categories, now):
        return (
            self.status == "approved"
            and self.period.status(now) == "current"
            and zone in self.zones
            and self.category in categories
        )


class VehiclePermit(Permit):
    def get_holder_name(self):
        return self.holder


class VisitorPermit(Permit):
    def get_holder_name(self):
        return "Host: " + self.holder


@dataclass
class AccessRequest(ABC):
    vehicle: str
    holder: str
    category: str
    zones: list
    start: int
    end: int
    visitor: str = ""
    status: str = "pending"

    @abstractmethod
    def validate_holder(self, vehicles):
        """Each request type defines which vehicle the applicant may use."""

    def issue(self, request_id, vehicles):
        require(self.status == "pending", "Request has already been decided.")
        self.validate_holder(vehicles)
        return self.create_permit(request_id)

    @abstractmethod
    def create_permit(self, request_id):
        """Return a permit of the matching type."""


class PermitRequest(AccessRequest):
    def create_permit(self, request_id):
        return VehiclePermit(
            self.vehicle, self.holder, self.category, self.zones, self.start, self.end, request_id
        )

    def validate_holder(self, vehicles):
        car = vehicles.get(self.vehicle)
        require(
            car and car["active"] and car["owner"] == self.holder, "Select one of your active vehicles."
        )


class VisitRequest(AccessRequest):
    def create_permit(self, request_id):
        return VisitorPermit(
            self.vehicle, self.holder, self.category, self.zones, self.start, self.end, request_id
        )

    def validate_holder(self, vehicles):
        require(self.visitor.strip() and self.category == "visitor", "Visitor name required.")
        require(self.vehicle not in vehicles, "Use the campus permit process for registered vehicles.")


@dataclass
class ParkingSpace:
    zone: str
    state: str = "unknown"
    measured: int = 0
    received: int = 0
    offline: bool = False

    def effective(self, now):
        if self.offline:
            return "offline"
        if not self.measured or now - self.measured > 60:
            return "unknown"
        return self.state

    def accept(self, state, measured, now):
        require(state in ("available", "occupied"), "Unknown reading.")
        require(measured <= now, "Future measurement.")
        require(not self.offline, "Space is out of service.")
        if measured <= self.measured:
            return False
        self.state, self.measured, self.received = state, measured, now
        return True


@dataclass
class Fine:
    amount: str
    currency: str
    version: str
    status: str = "unpaid"
    paid_on: int = 0

    def settle(self, amount, currency, date):
        require(self.status == "unpaid", "Only unpaid fines can be settled.")
        require((amount, currency) == (self.amount, self.currency), "Amount or currency mismatch.")
        self.status, self.paid_on = "paid", date


@dataclass
class UserAccount:
    role: str
    salt: str
    digest: str
    enabled: bool = True
    revision: int = 0

    def change_access(self, mode, role, roles):
        if mode == "assign":
            require(role in roles, "Unknown role.")
            self.role = role
        else:
            require(mode in ("enable", "disable"), "Invalid account operation.")
            self.enabled = mode == "enable"
        self.revision += 1


@dataclass(frozen=True)
class ParkingZone:
    name: str
    categories: list

    def summary(self, spaces, now):
        operational = [s for s in spaces if s.zone == self.name and not s.offline]
        states = [s.effective(now) for s in operational]
        status = "incomplete" if "unknown" in states else "current"
        if not states:
            status = "no operational spaces"
        elif states.count("occupied") == len(states):
            status = "full"
        return {
            "categories": ", ".join(self.categories),
            "available": states.count("available"),
            "unknown": states.count("unknown"),
            "total": len(states),
            "status": status,
            "latest": max((s.measured for s in operational), default=0),
        }


@dataclass(frozen=True)
class OccupancyReading:
    event: str
    space: str
    state: str
    measured: int
    received: int


@dataclass(frozen=True)
class FineRule:
    code: str
    description: str
    effective: int
    amount: str
    currency: str

    def covers(self, incident):
        return self.code == incident["code"] and self.effective <= incident["occurred"]


@dataclass
class Violation:
    vehicle: str
    owner: str
    occurred: int
    location: str
    code: str
    description: str
    status: str = "recorded"


@dataclass(frozen=True)
class SettlementEvidence:
    reference: str
    amount: str
    currency: str
    date: int
    recorder: str
    recorded: int


@dataclass(frozen=True)
class Gate:
    zone: str
    categories: list

    def accepts(self, permit, now):
        return permit.valid_for(self.zone, self.categories, now)


@dataclass
class GateVerification:
    gate: str
    decision: str
    reason: str
    time: int
    execution: str = "unconfirmed"

    def record(self, status):
        require(self.execution == "unconfirmed", "An outcome was already recorded.")
        require(status != "opened" or self.decision == "allow", "Opening was not authorized.")
        self.execution = status


@dataclass(frozen=True)
class AuditEntry:
    actor: str
    time: int
    action: str
    record: str
    outcome: str = "success"
