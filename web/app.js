"use strict";
const $ = (id) => document.getElementById(id);
const accounts = {
  driver: "Driver",
  driver2: "Second driver",
  host: "Campus host",
  host2: "Second host",
  permits: "Parking administration",
  officer: "Parking officer",
  finance: "Finance",
  management: "Management",
  security: "Gate security",
  sensor: "Occupancy simulator",
  admin: "System administrator",
};
for (const [key, label] of Object.entries(accounts))
  $("account").add(new Option(label + " · " + key, key));

// Only actions authorized by the server are offered to this account.
const forms = {
  register: ["Register vehicle", "plate region kind"],
  change_vehicle: ["Manage vehicle", "vehicle mode plate region kind reason"],
  request: ["Request permit", "vehicle category zones start end"],
  visit: ["Request visit", "visitor plate region zones start end"],
  decide: ["Decide request", "request decision reason"],
  status: ["Change permit status", "permit status reason"],
  cancel_visit: ["Cancel visit", "request reason"],
  zone: ["Create zone", "zone categories"],
  space: ["Add space", "space zone"],
  service: ["Manage space", "space mode"],
  reading: ["Send reading", "space state event measured"],
  rule: ["Add rule version", "code description amount currency effective"],
  violation: ["Record violation", "plate region location occurred code description"],
  review: ["Review violation", "violation decision reason"],
  settle: ["Record settlement", "fine reference date amount currency"],
  cancel_fine: ["Cancel fine", "fine reason"],
  verify: ["Check gate entry", "gate plate region outage"],
  execution: ["Record gate outcome", "operation event execution"],
  account: ["Manage account", "user mode role"],
  redact: ["Apply 90-day retention", ""],
};
const labels = {
  plate: "Plate number",
  region: "Issuing jurisdiction",
  kind: "Vehicle type",
  zones: "Zones (comma-separated)",
  categories: "Eligible categories (comma-separated)",
  event: "Event ID",
  mode: "Operation",
  user: "Account",
  measured: "Measured at (blank = now)",
  date: "Payment date and time",
  occurred: "Incident time",
  reference: "External receipt reference",
  effective: "Effective from",
  operation: "Gate operation",
  outage: "Verification service",
  code: "Rule code",
  paid_on: "Paid on",
  at: "Decision time",
  by: "Decided by",
  active: "Active",
  validity: "Time validity",
  status: "Status",
  state: "Reading",
  visitor: "Visitor name",
};
const timestamps = [
  "measured",
  "effective",
  "occurred",
  "start",
  "end",
  "date",
  "paid_on",
  "at",
  "time",
  "received",
  "closed",
  "executed",
  "recorded",
];
const defaults = {
  region: "JO",
  kind: "Car",
  zones: "North",
  categories: "student, staff, visitor",
  currency: "JOD",
  code: "NP",
};
let view,
  generation = 0,
  loading = false;
const title = (key) => labels[key] || key[0].toUpperCase() + key.slice(1).replaceAll("_", " ");
const node = (tag, text) => {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  return el;
};
function choices(action, key) {
  const fixed = {
    category: ["student", "staff"],
    status: ["suspended", "cancelled"],
    state: ["available", "occupied"],
    decision: action === "review" ? ["confirm", "cancel"] : ["approve", "reject"],
    mode: {
      account: ["disable", "enable", "assign"],
      service: ["offline", "restore"],
      change_vehicle: ["edit", "archive"],
    }[action],
    execution: ["opened", "closed", "failed"],
    outage: ["online", "unavailable"],
    role: Object.keys(accounts).filter((k) => !k.endsWith("2")),
  };
  if (fixed[key]) return fixed[key];
  if ((action === "space" && key === "space") || (action === "zone" && key === "zone")) return;
  const table = {
    vehicle: "vehicles",
    zone: "zones",
    gate: "zones",
    operation: "checks",
    user: "users",
    request: "requests",
    fine: "fines",
    permit: "permits",
    space: "spaces",
    violation: "violations",
  }[key];
  if (!table) return;
  return Object.keys(view[table]).filter((id) => {
    const row = view[table][id];
    if (key === "user") return id !== view.user;
    if (action === "decide") return row.status === "pending";
    if (action === "cancel_visit")
      return row.category === "visitor" && ["pending", "approved"].includes(row.status);
    if (action === "settle") return row.status === "unpaid";
    if (action === "status") return row.status !== "cancelled";
    return true;
  });
}
function localTime(minutes) {
  const date = new Date(Date.now() + minutes * 60000);
  return new Date(date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
}
function conditionalFields() {
  const action = $("picker").value;
  const mode = $("work").elements.namedItem("mode")?.value;
  for (const el of $("fields").querySelectorAll("input,select")) {
    let skip = false;
    if (action === "change_vehicle") {
      if (["plate", "region", "kind"].includes(el.name)) skip = mode === "archive";
      if (el.name === "reason") skip = mode === "edit";
    }
    if (el.name === "role") skip = mode !== "assign";
    el.disabled = el.parentElement.hidden = skip;
  }
}
function renderForm() {
  const action = $("picker").value;
  const [heading, fields] = forms[action];
  $("fields").replaceChildren();
  $("submit").textContent = heading;
  for (const key of fields.split(" ").filter(Boolean)) {
    const label = node("label", title(key));
    const options = choices(action, key);
    const input = node(options ? "select" : "input");
    input.name = key;
    input.required = key !== "measured";
    if (options) {
      for (const item of options) input.add(new Option(item, item));
      if (!options.length) input.add(new Option("No eligible records", ""));
    } else if (timestamps.includes(key)) {
      input.type = "datetime-local";
      if (key !== "measured")
        input.value = localTime(key === "end" ? 60 : key === "effective" ? -1440 : 0);
    } else {
      input.maxLength = 90;
      input.value = defaults[key] || "";
      if (key === "event") input.value = action + "-" + Date.now();
      if (key === "amount") input.inputMode = "decimal";
    }
    label.append(input);
    $("fields").append(label);
    if (key === "mode") input.onchange = conditionalFields;
  }
  if (action === "redact")
    $("fields").append(
      node("p", "Remove identifiers from eligible closed records. This cannot be undone."),
    );
  conditionalFields();
}
function format(key, v) {
  if (key === "history" && v)
    return v
      .map(
        (item) =>
          item.status + " · " + item.reason + " · " + item.by + " · " + format("at", item.at),
      )
      .join(" / ");
  if (timestamps.includes(key)) return v ? new Date(v * 1000).toLocaleString() : "—";
  if (Array.isArray(v)) return v.join(", ");
  if (typeof v === "boolean") return v ? "Yes" : "No";
  return v ?? "—";
}
function records(key, rows) {
  const box = node("section");
  box.className = "panel";
  const entries = Array.isArray(rows)
    ? rows
    : Object.entries(rows).map(([id, row]) => ({ id, ...row }));
  box.append(node("h2", title(key) + " · " + entries.length));
  if (!entries.length) {
    const p = node("p", "No records yet.");
    p.className = "empty";
    box.append(p);
    return box;
  }
  const scroll = node("div"),
    table = node("table"),
    tr = node("tr");
  scroll.className = "scroll";
  const keys = [...new Set(entries.flatMap((row) => Object.keys(row)))].filter((k) => k !== "key");
  for (const k of keys)
    tr.append(
      node("th", { id: "ID", zones: "Zones", measured: "Measured", state: "State" }[k] || title(k)),
    );
  table.append(tr);
  for (const row of entries) {
    const line = node("tr");
    for (const k of keys) line.append(node("td", format(k, row[k])));
    table.append(line);
  }
  scroll.append(table);
  box.append(scroll);
  return box;
}
function render(d, reset) {
  const prev = view;
  view = d;
  $("login").hidden = true;
  $("profile").hidden = $("desk").hidden = false;
  $("who").textContent = d.user;
  $("notice").textContent = d.notice + " Readings older than 60 seconds count as unknown.";
  $("role").textContent = accounts[d.role].toUpperCase();
  $("clock").textContent = "Checked " + new Date(d.now * 1000).toLocaleTimeString();
  $("zones").replaceChildren();
  for (const [name, z] of Object.entries(d.zones)) {
    const card = node("section");
    card.className = "zone " + z.status;
    card.append(
      node("h2", name + " · " + z.status),
      node("strong", z.available + " available"),
      node("p", z.unknown + " unknown / " + z.total + " in service · " + z.categories),
      node("p", z.latest ? "Latest reading " + format("time", z.latest) : "No readings yet"),
    );
    $("zones").append(card);
  }
  if (!prev || d.user !== prev.user || d.role !== prev.role) {
    $("picker").replaceChildren();
    for (const action of d.actions) $("picker").add(new Option(forms[action][0], action));
    $("message").textContent = "";
    reset = true;
  }
  if (reset) renderForm();
  const tables = Object.keys(d).filter(
    (k) => !["notice", "role", "actions", "zones", "user", "now"].includes(k),
  );
  if (reset || tables.some((k) => JSON.stringify(d[k]) !== JSON.stringify(prev[k]))) {
    $("records").replaceChildren(...tables.map((key) => records(key, d[key])));
  }
}
function signedOut() {
  generation++;
  view = null;
  $("profile").hidden = $("desk").hidden = true;
  $("login").hidden = false;
  $("signin").reset();
  $("records").replaceChildren();
  $("loginError").textContent = "";
}
async function call(data) {
  const res = await fetch("/api", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const json = await res.json();
  if (res.status === 401 || /Access changed|Account disabled/.test(json.error)) signedOut();
  if (!res.ok) throw new Error(json.error);
  return json.result;
}
async function refresh(reset = false) {
  const when = ++generation;
  try {
    const d = await call({ action: "view" });
    if (when === generation) render(d, reset);
  } catch (e) {
    if (!view) {
      signedOut();
      if (e.message !== "Sign in to continue.") $("loginError").textContent = e.message;
    } else {
      $("zones").replaceChildren(node("p", "Availability unavailable. Reconnecting…"));
      $("clock").textContent = "Offline";
    }
  }
}
$("signin").onsubmit = async (e) => {
  e.preventDefault();
  try {
    await call({ action: "login", ...Object.fromEntries(new FormData(e.target)) });
    $("signin").reset();
    await refresh(true);
  } catch (err) {
    $("loginError").textContent = err.message;
  }
};
$("logout").onclick = async () => {
  await call({ action: "logout" });
  signedOut();
};
$("picker").onchange = () => {
  $("message").textContent = "";
  renderForm();
};
$("work").onsubmit = async (e) => {
  e.preventDefault();
  const data = { action: $("picker").value, ...Object.fromEntries(new FormData(e.target)) };
  if (data.action === "redact" && !confirm("Apply retention now?")) return;
  for (const k of timestamps)
    if (k in data) data[k] = Math.floor((data[k] ? Date.parse(data[k]) : Date.now()) / 1000);
  if ("outage" in data) data.outage = data.outage === "unavailable";
  loading = $("submit").disabled = true;
  try {
    const note = await call(data);
    $("message").className = "";
    $("message").textContent = "Result · " + note;
    await refresh(true);
  } catch (err) {
    $("message").className = "error";
    $("message").textContent = err.message;
  } finally {
    loading = $("submit").disabled = false;
  }
};
refresh(true);
setInterval(() => {
  if (view && !loading) refresh();
}, 3000);
