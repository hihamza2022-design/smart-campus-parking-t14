# Smart Campus Parking & Permit Management System

Phase 3 · Software Engineering · Fall 2026 · Team 14 · TA Doaa Ghaleb

[GitHub repository](https://github.com/hihamza2022-design/smart-campus-parking-t14) · [Refined design and test record](docs/Phase3_Doaa_T14.pdf) · [Test run](docs/test-run.txt)

## Run locally

Extract the ZIP and open a terminal in the folder containing this README. The prototype runs offline with Python 3.9 or later and its standard SQLite module. It requires no extra packages, cloud accounts or API keys.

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

Start with a fresh database and run the steps in order to reproduce the IDs in the report. Use the action menu to switch tasks. Scroll horizontally to see all table columns. The browser shows local time and the server stores UTC seconds.

| Step | Account | Action and expected result |
|---|---|---|
| 1 | driver | Register car JO/12345 twice. Only one record should appear. Request a student permit for North using the default one-hour period. The request ID is R001. |
| 2 | permits | Choose Decide request and approve R001 with a reason. The system issues P002. |
| 3 | security | Check JO/12345 at North (ALLOW) and South (DENY). Simulate an outage at North (UNAVAILABLE). The gate must stay closed. A separate report records whether it actually opened. |
| 4 | sensor | Mark N1 available and leave the measurement time blank. North should show one available space and one unknown. After more than 60 seconds without another reading, check the next refresh. Both spaces should be unknown. |
| 5 | host | Request a North visit for Sample Guest, JO/555. Keep the default dates. Look for R006. |
| 6 | permits | Add rule NP with the description No parking and a rate of 10 JOD effective yesterday. |
| 7 | officer | Record a violation for JO/12345 at North under NP. Enter a description and confirm V008 with a reason. Check for fine F009. |
| 8 | finance | Try receipt X1 for 9 JOD, then 10 JOD. Only the second amount should settle F009. The admin audit log should show the settlement without X1. |
| 9 | permits, then host | Approve R006 with a reason. Switch to host, find visitor permit P010 and cancel the visit with a reason. Check that P010 changes to cancelled. |
| 10 | finance | Stop the server and restart it with the same database. Sign in again and check that F009 is still paid and X1 is present. |
| 11 | admin, then driver2 | Disable driver2 in Manage account and verify that login fails. Sign back in as admin and enable driver2. Check that driver2 can sign in but cannot see the first driver's records. |

The PDF records the browser results. The automated tests cover concurrent approvals and exact time boundaries, including the 90-day retention period.

## Refined design and traceability

The implementation follows T14’s revised Phase 1 requirements and Sections 7, 10 and 11 of Phase 2. Each acceptance test (AT) shares its number with the corresponding functional requirement (FR). Search for `test_AT` in [the acceptance suite](tests/test_acceptance.py). Integration tests cover HTTP access, rollback and reopening, and the retention timer.

### Team responsibilities and manual testing

Each member is responsible for repeating the manual test on their page. M01–M04 refer to the browser checks in the PDF. The step numbers refer to the shared walkthrough above. For a live demonstration, follow the records shown on screen if you change the order.

| Member | Responsibility | Manual test | Reference |
|---|---|---|---|
| Hamza | MVC architecture and user account operations | M01 · Disable and restore an account, then verify driver isolation (step 11) | app.py, web/, ParkingApp, AdminController, UserAccount |
| Abdulrahman | Core classes from Section 11, encapsulation, inheritance, polymorphism and abstraction | M02 · Compare the two permit types and cancel the hosted visit (steps 1, 2, 5, 9) | parking/models.py, AccessRequest, Permit, TimePeriod, Fine |
| Ahmed | Permit processing, space allocation and status checks | M03 · Issue a permit, check two gates and test fresh and stale occupancy (steps 1–4) | PermitController, ParkingController, EntryController |
| Abdeen | Violation processing, fine processing and data persistence | M04 · Confirm a violation, reject a mismatch, settle and reopen the database (steps 6–8, 10) | EnforcementController, Fine, SQLiteStore |

M02 and M03 share the same driver permit. Issue it once in step 2 and use it for both checks.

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
- The demo maps one gate to each zone and accepts simulated device reports. It uses a host-linked vehicle key for guests. A permit authorizes entry and never reserves a physical spot. If nobody sends a new reading for more than 60 seconds, the space returns to unknown. No physical barriers, external payment services or hardware are connected.
- SQLite stores one JSON snapshot under a write transaction. A failed operation rolls back both the change and its audit record. This is simple for a small class demo. A large deployment would need indexed tables, real identity management, authenticated device interfaces and TLS.
- The retention check runs at startup and every minute while the app runs. It removes identifying fields and payment references from eligible records and hides those records from normal views. It is logical redaction, without a guarantee of forensic erasure of disk pages, backups or free text.
- The server accepts HTTP connections only from this computer. The test results cover the cases listed above. They do not verify the ten-minute load target, monthly availability, usability with ten participants or production security certification.
