"use strict";

const $ = (id) => document.getElementById(id);
const steps = {
  pending: ["Awaiting review", "Approve as reviewer", "reviewer", "approve"],
  approved: ["Approved", "Apply & verify", "operator", "apply"],
  verified: ["Verified", "Roll back", "operator", "rollback"],
  restored: ["Restored", "", "operator"],
  rolled_back: ["Rolled back", "", "operator"],
  declined: ["Declined", "", "reviewer"],
  denied: ["Denied", "", "requester"],
  review: ["Needs details", "", "requester"],
  no_change: ["Already set", "", "requester"],
};
const names = {
  form: "Explicit port",
  alias: "Service name",
  prose: "Free text",
  unclear: "Needs clarification",
};
let demo,
  current,
  busy = false;

async function request(path, role, body) {
  const headers = role ? { "X-Demo-Token": demo.tokens[role] } : {};
  const options = { headers };
  if (body) {
    headers["Content-Type"] = "application/json";
    options.method = "POST";
    options.body = JSON.stringify(body);
  }
  const response = await fetch("/api/" + path, options);
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(
      typeof payload.detail === "string"
        ? payload.detail
        : "Please check your request.",
    );
  }
  return payload;
}

async function run(task) {
  if (busy) return;
  busy = true;
  $("error").hidden = true;
  const controls = document.querySelectorAll("input,button,select,textarea");
  controls.forEach((item) => (item.disabled = true));
  try {
    await task();
  } catch (error) {
    $("error").textContent = error.message;
    $("error").hidden = false;
  } finally {
    controls.forEach((item) => (item.disabled = false));
    busy = false;
  }
}

function element(tag, text, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

function route(proposal, status) {
  const flow = proposal.flow;
  $("route").hidden = !flow;
  $("grants").replaceChildren();
  if (!flow) return;
  $("source").textContent = flow.source;
  $("destination").textContent = flow.destination;
  $("left").textContent = demo.nodes[flow.source] + " · client";
  $("right").textContent = demo.nodes[flow.destination] + " · server";
  $("service").textContent = Object.keys(demo.services).find(
    (name) => demo.services[name] === flow.port,
  );
  $("port").textContent = "TCP/" + flow.port;
  $("route").classList.toggle(
    "blocked",
    ["denied", "declined", "review", "restored", "rolled_back"].includes(
      status,
    ),
  );
  if (["denied", "review", "declined"].includes(status)) return;
  const labels = {
    verified: "Added",
    rolled_back: "Removed",
    restored: "Restored",
  };
  [flow.source, flow.destination].forEach((name, index) => {
    const direction = index ? "inbound" : "outbound";
    const added = proposal.additions.some((grant) =>
      grant.includes(" / " + direction + " / "),
    );
    const line = element("li", "");
    const label = added ? labels[status] || "+ Add" : "Keep";
    line.append(
      element("span", index ? "Inbound" : "Outbound"),
      document.createTextNode(demo.nodes[name] + " · " + name),
      element("b", label, added ? "" : "neutral"),
    );
    $("grants").append(line);
  });
}

function timeline(events, state) {
  const list = $("log");
  list.replaceChildren();
  function add(title, detail, kind) {
    const row = element("li", "", kind);
    row.append(
      element("i", kind === "done" ? "✓" : list.children.length + 1),
      element("strong", title),
      element("p", detail),
    );
    list.append(row);
  }
  for (const event of events) {
    const name =
      event.action === "submit"
        ? "Submitted"
        : event.action === "confirm"
          ? "Confirmed"
          : steps[event.status][0];
    add(name + " · " + event.actor, event.message, "done");
    list.lastChild.title = event.time + " · " + event.digest;
  }
  if (!events.length)
    add("Preview", "Check the direction and service before you submit.", "now");
  if (state === "pending")
    add(
      "Reviewer",
      "Compare the ticket with the two grants.",
      events.length ? "now" : "",
    );
  if (state === "pending" || state === "approved")
    add(
      "Operator",
      "Apply the additions and read them back.",
      state === "approved" ? "now" : "",
    );
  if (state === "verified")
    add("Optional rollback", "Remove this ticket’s additions only.", "now");
}

async function refresh(record) {
  current = record;
  const saved = !!record.id;
  const { proposal } = record;
  const status = record.status || proposal.decision;
  const [label, action, actor] = steps[status];
  const role = saved ? actor : "requester";
  $("new").hidden = !saved;
  $("examples").hidden = saved;
  $("ticket").readOnly = saved;
  if (saved) $("ticket").value = record.ticket;
  fitText();
  $("preview").hidden = true;
  $("reading").textContent = record.events?.some(
    (event) => event.action === "confirm",
  )
    ? "Direction and service confirmed by the requester"
    : proposal.decision === "review" && proposal.flow
      ? demo.live
        ? "Local model suggestion · confirm before use"
        : "Recorded model suggestion · confirm before use"
      : "One connection per ticket · client → server service";
  $("number").textContent = saved ? "#" + record.id.slice(0, 7) : "Draft";
  $("title").textContent =
    status === "review" && proposal.flow
      ? "Suggested connection"
      : ["pending", "approved"].includes(status)
        ? "Proposed change"
        : status === "verified"
          ? "Verified change"
          : "Review result";
  $("reason").textContent =
    saved &&
    ["verified", "restored", "rolled_back", "declined"].includes(status)
      ? record.events.at(-1).message
      : proposal.reason;
  $("state").textContent = saved || status !== "pending" ? label : "Preview";
  $("state").dataset.state = status;
  $("decline").hidden = !saved || status !== "pending";
  $("simulate").hidden = status !== "approved";
  $("fault").checked = false;
  $("advance").hidden = saved && !action;
  $("advance").textContent = saved
    ? action
    : status === "pending"
      ? "Submit for review  →"
      : "Record outcome";
  const canConfirm = saved && status === "review" && proposal.flow;
  $("correction").hidden = !canConfirm;
  if (canConfirm) {
    const { source, destination, port } = proposal.flow;
    $("direction").replaceChildren(
      new Option("Choose after checking with the requester", ""),
      new Option(source + " → " + destination + " · TCP/" + port, "forward"),
      new Option(destination + " → " + source + " · TCP/" + port, "reverse"),
    );
    $("advance").textContent = "Confirm as requester";
    $("advance").hidden = true;
  } else if (!saved && status === "review" && proposal.flow) {
    $("advance").textContent = "Request confirmation";
  }
  route(proposal, status);
  timeline(record.events || [], status);
  const query = {
    requester: "Identify the client",
    reviewer: "Check both zones",
    operator: "Verify the change",
  }[role];
  const q = role === "operator" && status !== "approved" ? "Rollback" : query;
  const [history, notes] = await Promise.all([
    request("history", role),
    request("guide?q=" + encodeURIComponent(q), role),
  ]);
  $("history").replaceChildren(new Option("New request", ""));
  for (const row of history.recent) {
    $("history").add(
      new Option(
        "#" + row.id.slice(0, 7) + " · " + steps[row.status][0],
        row.id,
      ),
    );
  }
  $("history").value = record.id || "";
  $("audit").textContent =
    history.head === "0".repeat(64)
      ? "Ledger ready · empty"
      : "Ledger checked · " + history.head.slice(0, 10);
  $("role").textContent = role;
  $("section").textContent = notes[0].section;
  $("note").textContent = notes[0].content.split("\n").slice(1).join(" ");
  $("citation").textContent = notes[0].chunk_id;
}

function fitText() {
  $("ticket").style.height = "auto";
  $("ticket").style.height = $("ticket").scrollHeight + "px";
}

async function preview() {
  const text = $("ticket").value.trim();
  if (!text) throw new Error("Enter a connection first.");
  await refresh(await request("preview", "requester", { text }));
}

async function start() {
  $("ticket").value = "stats → proof metrics";
  $("examples").value = "";
  await preview();
}

async function act(action) {
  const path = "changes/" + current.id;
  const role = steps[current.status][2];
  await refresh(
    await request(path, role, {
      action,
      simulate_failure: action === "apply" && $("fault").checked,
    }),
  );
}

$("ticket").oninput = () => {
  fitText();
  $("examples").value = "";
  $("preview").hidden = false;
  $("advance").hidden = true;
  $("route").hidden = true;
  $("grants").replaceChildren();
  $("state").textContent = "Draft";
  $("title").textContent = "Preview the updated request";
  $("reason").textContent =
    "The preview reads the current inventory without saving a ticket.";
  $("reading").textContent =
    "One connection per ticket · client → server service";
  timeline([], "draft");
};
$("entry").onsubmit = (event) => {
  event.preventDefault();
  if (!$("ticket").readOnly) run(preview);
};
$("new").onclick = () => run(start);
$("examples").onchange = () =>
  run(async () => {
    if (!$("examples").value) return start();
    $("ticket").value = $("examples").value;
    $("ticket").oninput();
    await preview();
  });
$("history").onchange = () =>
  run(async () => {
    if (!$("history").value) return start();
    await refresh(await request("changes/" + $("history").value, "requester"));
  });
$("decline").onclick = () => run(() => act("decline"));
$("advance").onclick = () =>
  run(async () => {
    if (!current.id) {
      await refresh(
        await request("changes", "requester", {
          text: $("ticket").value.trim(),
        }),
      );
    } else if (current.status === "review" && current.proposal.flow) {
      const flow = { ...current.proposal.flow };
      if (!$("direction").value) return;
      if ($("direction").value === "reverse") {
        [flow.source, flow.destination] = [flow.destination, flow.source];
      }
      await refresh(
        await request("changes/" + current.id + "/confirm", "requester", flow),
      );
    } else {
      await act(steps[current.status][3]);
    }
  });
$("direction").onchange = () => {
  $("advance").hidden = !$("direction").value;
};
window.addEventListener("resize", fitText);
run(async () => {
  demo = await request("demo");
  if (demo.live) $("backend").textContent = "Rules & local model · live";
  const examples = await request("examples", "requester");
  $("examples").add(new Option("Try another ticket", ""));
  for (const [group, label] of Object.entries(names)) {
    const section = document.createElement("optgroup");
    section.label = label;
    examples
      .filter((row) => row.group === group)
      .forEach((row) => section.append(new Option(row.text, row.text)));
    $("examples").append(section);
  }
  await start();
});
