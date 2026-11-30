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

let generation = 0;
let pending = null;
let opened = false;

function setBusy(busy) {
  tokenInput.disabled = busy;
  openButton.disabled = busy;
  refreshButton.disabled = busy || !opened;
  statusFilter.disabled = busy || !opened;
}

function setStatus(message) {
  statusLine.textContent = message;
}

function hideAuthError() {
  authError.hidden = true;
  authError.textContent = "";
}

function showAuthError(message) {
  opened = false;
  day.hidden = true;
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

function renderSummary(summary) {
  for (const field of ["at", "accepted", "delivered", "value"]) {
    document.querySelector(`[data-testid="summary-${field}"]`).textContent =
      String(summary[field]);
  }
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
    row.append(identity, status, load, route);
    fragment.append(row);
  }
  courierRows.replaceChildren(fragment);
  document.querySelector("#couriers-empty").hidden = couriers.length !== 0;
}

function renderOrders(result) {
  const fragment = document.createDocumentFragment();
  for (const order of result.orders) {
    const row = document.createElement("div");
    row.className = "row order-row";
    row.setAttribute("data-testid", `order-${order.order_id}`);
    const identity = cell("Order", order.order_id);
    identity.querySelector(".value").classList.add("identity");
    const status = cell("Status", order.status,
                        `order-${order.order_id}-status`);
    const courier = cell("Courier", order.courier_id ?? "",
                         `order-${order.order_id}-courier`);
    row.append(identity, status, courier);
    fragment.append(row);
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
  if (!response.ok) throw new Error(`The service returned HTTP ${response.status}.`);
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
    setStatus("Day loaded. Use Refresh to read the latest state.");
  } catch (error) {
    if (current !== generation) return;
    if (error.auth) {
      showAuthError("The operations token was not accepted. Check it and open the day again.");
    } else {
      if (!ordersOnly) {
        opened = false;
        day.hidden = true;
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

openButton.addEventListener("click", () => load(false));
refreshButton.addEventListener("click", () => load(false));
statusFilter.addEventListener("change", () => {
  if (opened) load(true);
});
tokenInput.addEventListener("keydown", event => {
  if (event.key === "Enter") load(false);
});
