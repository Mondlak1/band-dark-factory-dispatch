"use strict";

const tokenInput = document.querySelector('[data-testid="console-token"]');
const openButton = document.querySelector('[data-testid="console-open"]');
const refreshButton = document.querySelector('[data-testid="console-refresh"]');
const statusFilter = document.querySelector('[data-testid="orders-status"]');
const authError = document.querySelector('[data-testid="console-error"]');
const statusLine = document.querySelector("#console-status");
const day = document.querySelector("#day");
const courierRows = document.querySelector('[data-testid="couriers"]');
const orderRows = document.querySelector('[data-testid="orders"]');
const lookupInput = document.querySelector("#order-lookup");
const lookupButton = document.querySelector("#lookup-open");
const lookupError = document.querySelector("#lookup-error");
const lookupResult = document.querySelector("#lookup-result");
const updatedLine = document.querySelector("#last-updated");

let generation = 0;
let pending = null;
let opened = false;
const expandedCouriers = new Set();
const expandedOrders = new Set();

function setBusy(busy) {
  tokenInput.disabled = busy;
  openButton.disabled = busy;
  refreshButton.disabled = busy || !opened;
  statusFilter.disabled = busy || !opened;
  lookupInput.disabled = busy || !opened;
  lookupButton.disabled = busy || !opened;
}

function setStatus(message) {
  statusLine.textContent = message;
}

function readableTime(seconds) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds % 3600 / 60);
  const remainder = seconds % 60;
  return [hours, minutes, remainder].map(n => String(n).padStart(2, "0")).join(":");
}

function readableMoney(agorot) {
  const sign = agorot < 0 ? "−" : "";
  const absolute = Math.abs(agorot);
  const whole = Math.floor(absolute / 100).toLocaleString("en-US");
  return `${sign}₪${whole}.${String(absolute % 100).padStart(2, "0")}`;
}

function markUpdated() {
  updatedLine.textContent = `Last updated: ${new Date().toLocaleTimeString()}. Automatic refresh every 15 seconds.`;
  updatedLine.hidden = false;
}

function hideAuthError() {
  authError.hidden = true;
  authError.textContent = "";
}

function showAuthError(message) {
  opened = false;
  day.hidden = true;
  updatedLine.hidden = true;
  authError.textContent = message;
  authError.hidden = false;
  setStatus("The day is closed. Check the operations token and open it again.");
}

function cell(label, value, testId) {
  const wrapper = document.createElement("div");
  const heading = document.createElement("span");
  heading.className = "label";
  heading.textContent = label;
  const data = document.createElement("span");
  data.className = "value";
  data.textContent = value;
  if (testId) data.setAttribute("data-testid", testId);
  wrapper.append(heading, data);
  return wrapper;
}

function detailPanel(id, fields, expanded, openByDefault = false) {
  const panel = document.createElement("details");
  panel.open = openByDefault || expanded.has(id);
  panel.addEventListener("toggle", () => {
    if (panel.open) expanded.add(id);
    else expanded.delete(id);
  });
  const trigger = document.createElement("summary");
  trigger.textContent = "Details";
  const list = document.createElement("dl");
  for (const [label, exact, readable] of fields) {
    const pair = document.createElement("div");
    const term = document.createElement("dt");
    term.textContent = label;
    const data = document.createElement("dd");
    data.textContent = String(exact);
    if (readable) {
      const copy = document.createElement("span");
      copy.className = "detail-readable";
      copy.textContent = readable;
      data.append(copy);
    }
    pair.append(term, data);
    list.append(pair);
  }
  panel.append(trigger, list);
  return panel;
}

function orderRow(order, lookup = false) {
  const row = document.createElement("div");
  row.className = "row order-row";
  if (!lookup) row.setAttribute("data-testid", `order-${order.order_id}`);
  const identity = cell("Order", order.order_id);
  identity.querySelector(".value").classList.add("identity");
  const status = cell("Status", order.status,
                      lookup ? null : `order-${order.order_id}-status`);
  const courier = cell("Courier", order.courier_id ?? "",
                       lookup ? null : `order-${order.order_id}-courier`);
  const fields = [
    ["Customer", order.customer_id], ["Restaurant", order.restaurant_id],
    ["Drop-off", JSON.stringify(order.dropoff)],
    ["Price (agorot)", order.price, readableMoney(order.price)],
    ["Placed at", order.placed_at, readableTime(order.placed_at)],
    ["Ready at", order.ready_at, readableTime(order.ready_at)],
    ["Scheduled for", order.scheduled_for,
      order.scheduled_for === null ? null : readableTime(order.scheduled_for)],
    ["Second restaurant", order.second_restaurant_id],
    ["Second ready at", order.second_ready_at,
      order.second_ready_at === null ? null : readableTime(order.second_ready_at)],
    ["Promised by", order.promised_by, readableTime(order.promised_by)],
    ["Delivery estimate", order.eta,
      order.eta === null ? null : readableTime(order.eta)],
    ["Dispatched at", order.dispatched_at,
      order.dispatched_at === null ? null : readableTime(order.dispatched_at)],
    ["Picked up at", order.picked_up_at,
      order.picked_up_at === null ? null : readableTime(order.picked_up_at)],
    ["Second picked up at", order.second_picked_up_at,
      order.second_picked_up_at === null ? null : readableTime(order.second_picked_up_at)],
    ["Cancelled at", order.cancelled_at,
      order.cancelled_at === null ? null : readableTime(order.cancelled_at)],
    ["Delivered at", order.delivered_at,
      order.delivered_at === null ? null : readableTime(order.delivered_at)]
  ];
  row.append(identity, status, courier,
             detailPanel(order.order_id, fields, expandedOrders, lookup));
  return row;
}

function renderSummary(summary) {
  for (const field of ["at", "accepted", "delivered", "cancelled", "value"]) {
    document.querySelector(`[data-testid="summary-${field}"]`).textContent =
      String(summary[field]);
  }
  document.querySelector("#summary-at-readable").textContent = readableTime(summary.at);
  document.querySelector("#summary-value-readable").textContent =
    readableMoney(summary.value);
}

function renderCouriers(couriers) {
  const fragment = document.createDocumentFragment();
  for (const courier of couriers) {
    const row = document.createElement("div");
    row.className = "row courier-row";
    row.setAttribute("data-testid", `courier-${courier.courier_id}`);
    const identity = cell("Courier", courier.courier_id);
    identity.querySelector(".value").classList.add("identity");
    const status = cell("Status", courier.status,
                        `courier-${courier.courier_id}-status`);
    const load = cell("Load", `${courier.order_ids.length}/${courier.capacity}`,
                      `courier-${courier.courier_id}-load`);
    const route = cell("Route", courier.route.map(stop =>
      `${stop.action} ${stop.order_id}`).join(" > "),
      `courier-${courier.courier_id}-route`);
    const shift = cell("Shift", courier.shift ?
      `${courier.shift.start}-${courier.shift.end}` : "",
      `courier-${courier.courier_id}-shift`);
    route.classList.add("route-cell");
    const fields = [
      ["Location", JSON.stringify(courier.location)],
      ["Held order IDs", JSON.stringify(courier.order_ids)],
      ["Delivered count", courier.delivered_count],
      ["Offline", courier.offline]
    ];
    row.append(identity, status, load, shift, route,
               detailPanel(courier.courier_id, fields, expandedCouriers));
    fragment.append(row);
  }
  courierRows.replaceChildren(fragment);
  document.querySelector("#couriers-empty").hidden = couriers.length !== 0;
}

function renderOrders(result) {
  const fragment = document.createDocumentFragment();
  for (const order of result.orders) {
    fragment.append(orderRow(order));
  }
  orderRows.replaceChildren(fragment);
  document.querySelector("#orders-empty").hidden = result.orders.length !== 0;
  document.querySelector("#orders-more").hidden = !result.has_more;
}

async function read(path, token, signal) {
  const response = await fetch(path, {
    headers: { Authorization: `Bearer ${token}` },
    signal,
    cache: "no-store"
  });
  if (response.status === 401 || response.status === 403) {
    const error = new Error("The operations token was not accepted.");
    error.auth = true;
    throw error;
  }
  if (!response.ok) {
    const error = new Error(`The service returned HTTP ${response.status}.`);
    error.status = response.status;
    throw error;
  }
  return response.json();
}

function ordersPath() {
  const params = new URLSearchParams({ limit: "50" });
  if (statusFilter.value) params.set("status", statusFilter.value);
  return `/orders?${params}`;
}

async function load(ordersOnly = false) {
  const token = tokenInput.value;
  if (!token) {
    showAuthError("Enter the operations token before opening the day.");
    setBusy(false);
    return;
  }
  generation += 1;
  const current = generation;
  if (pending) pending.abort();
  const controller = new AbortController();
  pending = controller;
  const timeout = setTimeout(() => controller.abort(), 8000);
  hideAuthError();
  setBusy(true);
  setStatus(ordersOnly ? "Loading matching orders…" : "Loading the day…");
  try {
    if (ordersOnly) {
      const orders = await read(ordersPath(), token, controller.signal);
      if (current !== generation) return;
      renderOrders(orders);
    } else {
      const [summary, couriers, orders] = await Promise.all([
        read("/summary", token, controller.signal),
        read("/couriers", token, controller.signal),
        read(ordersPath(), token, controller.signal)
      ]);
      if (current !== generation) return;
      renderSummary(summary);
      renderCouriers(couriers.couriers);
      renderOrders(orders);
      opened = true;
      day.hidden = false;
    }
    markUpdated();
    setStatus("Day loaded. Use Refresh to read the latest state.");
  } catch (error) {
    if (current !== generation) return;
    if (error.auth) {
      showAuthError("The operations token was not accepted. Check it and open the day again.");
    } else {
      if (!ordersOnly) {
        opened = false;
        day.hidden = true;
        updatedLine.hidden = true;
      } else {
        orderRows.replaceChildren();
        document.querySelector("#orders-empty").hidden = true;
        document.querySelector("#orders-more").hidden = true;
      }
      setStatus(error.name === "AbortError"
        ? "The request timed out. Check the connection and try again."
        : `Could not read the service: ${error.message} Try again.`);
    }
  } finally {
    clearTimeout(timeout);
    if (current === generation) {
      pending = null;
      setBusy(false);
    }
  }
}

async function findOrder() {
  if (!opened) return;
  const id = lookupInput.value;
  if (!id) {
    lookupError.textContent = "Enter the complete order ID to find it.";
    lookupError.hidden = false;
    return;
  }
  generation += 1;
  const current = generation;
  if (pending) pending.abort();
  const controller = new AbortController();
  pending = controller;
  const timeout = setTimeout(() => controller.abort(), 8000);
  lookupError.hidden = true;
  lookupError.textContent = "";
  setBusy(true);
  setStatus(`Loading order ${id}…`);
  try {
    const order = await read(`/orders/${encodeURIComponent(id)}`,
                             tokenInput.value, controller.signal);
    if (current !== generation) return;
    lookupResult.replaceChildren(orderRow(order, true));
    setStatus(`Order ${id} loaded.`);
    markUpdated();
  } catch (error) {
    if (current !== generation) return;
    lookupResult.replaceChildren();
    if (error.auth) {
      showAuthError("The operations token was not accepted. Check it and open the day again.");
    } else {
      lookupError.textContent = error.status === 404
        ? `No order has ID ${id}. Check the ID and try again.`
        : error.name === "AbortError"
          ? "The order lookup timed out. Check the connection and try again."
          : `Could not read the order: ${error.message} Try again.`;
      lookupError.hidden = false;
      setStatus("The day remains open; the order lookup did not complete.");
    }
  } finally {
    clearTimeout(timeout);
    if (current === generation) {
      pending = null;
      setBusy(false);
    }
  }
}

openButton.addEventListener("click", () => load(false));
refreshButton.addEventListener("click", () => load(false));
lookupButton.addEventListener("click", findOrder);
lookupInput.addEventListener("keydown", event => {
  if (event.key === "Enter") findOrder();
});
statusFilter.addEventListener("change", () => {
  if (opened) load(true);
});
tokenInput.addEventListener("keydown", event => {
  if (event.key === "Enter") load(false);
});
setInterval(() => {
  if (opened && !pending) load(false);
}, 15000);
