# Smart Campus Parking & Permit Management System

Phase 3 · Software Engineering · Fall 2026 · Team 14 · TA Doaa Ghaleb

[GitHub repository](https://github.com/hihamza2022-design/smart-campus-parking-t14) · [Refined design and test record](docs/Phase3_Doaa_T14.pdf) · [Test run](docs/test-run.txt)

## Run locally

Extract the complete ZIP. Open a terminal in the directory containing this file. Use Python 3.9 or later with the standard SQLite module. No downloads, package installation, cloud accounts or API keys are needed to run the prototype.

| Task | macOS / Linux | Windows |
|---|---|---|
| Start and open the browser | `python3 app.py --open` | `py -3 app.py --open` |
| Run all tests | `python3 -m unittest discover -v` | `py -3 -m unittest discover -v` |
| Run Section 10 only | `python3 -m unittest tests.test_acceptance -v` | `py -3 -m unittest tests.test_acceptance -v` |

The default address is http://127.0.0.1:8765. Press Ctrl+C in the terminal to stop. The next start reuses `campus.sqlite`. To rehearse with a separate database and port, run `python3 app.py --db rehearsal.sqlite --port 8766 --open` with a new filename. Tests use temporary databases.

## Sign in

Use **Campus26!** with any demo account below. This shared classroom password is intentionally public. Only use fictional data. Select **Switch account** between roles. Each browser profile uses one active session.

| Account | Operations |
|---|---|
| driver, driver2 | Register, edit or archive own vehicles, request permits, inspect personal fines |
| host, host2 | Request and cancel visits, view the resulting permits |
| permits | Manage vehicles, permits, visits, zones, spaces and rule versions |
| sensor | Simulate occupancy reports with an event ID and measurement time |
| security | Simulate gate checks and execution reports |
| officer | Record, confirm or cancel violations |
| finance | Match external settlement evidence to an unpaid fine |
| management | Cancel a fine with a reason |
| admin | Enable, disable or reassign accounts, inspect audit entries and run retention |

## Manual walkthrough

Start with a fresh database. Use the action menu on the left. Scroll across wide tables to inspect later columns. Dates use the browser's local time and are stored as UTC seconds. IDs below assume this exact order.

1. **driver** — Register car 12345 in JO. Repeat it and check that only one vehicle exists. Request a student permit in North with the default one-hour interval. Expect R001.
2. **permits** — Choose Decide request. Approve R001 with a reason. Expect P002.
3. **security** — Check JO/12345 at North, then South. Expect ALLOW and DENY. Simulate an unavailable service at North. Expect UNAVAILABLE, with no opening. Decisions are separate from physical outcome reports.
4. **sensor** — Send an available reading for N1 with the measurement time blank. North shows one available and one unknown. Leave it untouched for over 60 seconds plus one refresh to see both become unknown.
5. **host** — Request a visit for Sample Guest, JO/555, North. Keep the default dates. Expect R006.
6. **permits** — Add rule NP, description No parking, 10 JOD, effective yesterday.
7. **officer** — Record JO/12345 at North, NP, with a description. Review V008 and confirm with a reason. Expect F009.
8. **finance** — Try reference X1 with 9 JOD, then 10 JOD. Only the second succeeds. **admin** can see a successful settlement for F009 without the receipt reference.
9. **permits** — Approve R006 with a reason. **host** sees visitor permit P010. Cancel the visit with a reason. Check that the permit changes to cancelled.
10. **finance** — Stop the server, then restart it with the same database. Sign in again. Verify F009 remains paid and X1 is still present.
11. **admin** — In Manage account, disable driver2. Attempt to sign in as driver2. Return to admin, enable driver2 and sign in again. The second account should have no access to the first driver's records.

The observed results are recorded in the PDF. Steps involving timing, concurrent transactions or 90 days also have deterministic checks in the test suite.

## Refined design and traceability

The reference is the submitted T14 revised Phase 1 plus Phase 2 sections 7, 10 and 11. Each AT number matches its FR number. Search for `test_AT` in [the acceptance suite](tests/test_acceptance.py). Integration tests cover HTTP access, rollback and reopening, and the retention timer.

### Team responsibilities and manual testing

Each member is responsible for repeating the manual test on their page. M01–M04 refer to the browser checks in the PDF. The step numbers refer to the shared walkthrough above. For a live demonstration, follow the records shown on screen if you change the order.

| Member | Responsibility | Manual test | Reference |
|---|---|---|---|
| Hamza | MVC architecture and user account operations | M01 · Disable and restore an account, then verify driver isolation (step 11) | app.py, web/, ParkingApp, AdminController, UserAccount |
| Abdulrahman | Core classes from Section 11, encapsulation, inheritance, polymorphism and abstraction | M02 · Compare the two permit types and cancel the hosted visit (steps 1, 2, 5, 9) | parking/models.py, AccessRequest, Permit, TimePeriod, Fine |
| Ahmed | Permit processing, space allocation and status checks | M03 · Issue a permit, check two gates and test fresh and stale occupancy (steps 1–4) | PermitController, ParkingController, EntryController |
| Abdeen | Violation processing, fine processing and data persistence | M04 · Confirm a violation, reject a mismatch, settle and reopen the database (steps 6–8, 10) | EnforcementController, Fine, SQLiteStore |

The automated tests are grouped by behaviour in the report. An example may draw on more than one member’s area.

```mermaid
flowchart LR
  V["View: web/"] -->|JSON| H["app.py: HTTP session"]
  H --> C["ParkingApp: role checks"]
  C --> A["Vehicle, permit and visit controllers"]
  C --> B["Parking and gate controllers"]
  C --> D["Enforcement and admin controllers"]
  A & B & D --> M["Model: parking/models.py"]
  C -->|transaction| R["Repository"]
  R --> S["SQLiteStore"]
```

```mermaid
classDiagram
    AccessRequest <|-- PermitRequest
    AccessRequest <|-- VisitRequest
    Permit <|-- VehiclePermit
    Permit <|-- VisitorPermit
    PermitRequest ..> VehiclePermit : creates
    VisitRequest ..> VisitorPermit : creates
    Permit *-- TimePeriod : period
    Vehicle "1" <-- "0..*" PermitRequest : identifies
    ParkingZone "1" -- "0..*" ParkingSpace
    ParkingSpace ..> OccupancyReading : accepts
    Gate ..> Permit : validates
    Gate ..> GateVerification : decision
    Violation "1" *-- "0..1" Fine
    Fine "1" *-- "0..1" SettlementEvidence
    Fine --> FineRule : version
    class AccessRequest {
      <<abstract>>
      +issue()
      +validate_holder()*
      +create_permit()*
    }
    class Permit {
      <<abstract>>
      +get_holder_name()*
      +valid_for()
      +reserves()
    }
```

### Implementation choices and limits

- The browser handles display and input. The Python server checks the signed-in account on every request. Changing access invalidates existing sessions. The prototype uses one active role per account to keep demonstrations of staff permissions separate. The Phase 2 model permits multiple roles.
- The demo maps one gate to each zone and accepts simulated device reports. It uses a host-linked vehicle key for guests. A permit authorizes entry and never reserves a physical spot. Sensor readings are manual, so silence naturally produces an unknown state. No physical barriers, external payment services or hardware are connected.
- SQLite stores one JSON snapshot under a write transaction. A failed operation rolls back both the change and its audit record. This is simple for a small class demo. A large deployment would need indexed tables, real identity management, authenticated device interfaces and TLS.
- The retention check runs at startup and every minute while the app runs. It removes identifying fields and payment references from eligible records and hides those records from normal views. It is logical redaction, without a guarantee of forensic erasure of disk pages, backups or free text.
- The project demonstrates core functions. It does not establish the ten-minute load target, monthly availability, a ten-person usability result or production security certification. Local HTTP is restricted to loopback. Test results cover the stated cases only.
