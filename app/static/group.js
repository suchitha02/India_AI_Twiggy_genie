// The guest page for a group order (/group/<code>). Guests have no account: they join with a
// name (and, if they like, a diet and allergies), add dishes, and see the shared list. They
// cannot preview, confirm or place anything. Everything is written with textContent.

const code = location.pathname.split("/").filter(Boolean).pop();
const KEY = `guest:${code}`;
let guestToken = sessionStorage.getItem(KEY);
let polling = null;
const $ = (id) => document.getElementById(id);
const DIET_NAMES = { nonveg: "No restriction", veg: "Veg", jain: "Jain", eggetarian: "Eggetarian" };

async function call(method, path, body) {
  const headers = { "Content-Type": "application/json" };
  if (guestToken) headers["X-Guest-Token"] = guestToken;
  let response;
  try {
    response = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  } catch {
    throw new Error("Could not reach the server. Check your connection.");
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.message || data.detail || "Something went wrong. Please try again.");
    error.status = response.status;
    throw error;
  }
  return data;
}

function say(text, kind = "") {
  $("group-message").textContent = text;
  $("group-message").classList.toggle("error", kind === "error");
}

function showList(group) {
  $("group-title").textContent = `Group order: ${group.restaurant.name}`;
  const minutes = Math.round(group.expires_in_seconds / 60);
  $("group-info").textContent = (group.restaurant.open_now ? "Open now" : "Closed now") +
    ` (hours ${group.restaurant.open_hours} IST). This link works for about ${minutes} more minutes.`;
  const rows = group.items.map((item) => {
    const row = document.createElement("li");
    row.className = "group-row";
    const text = document.createElement("span");
    text.textContent = `${item.guest}: ${item.quantity} x ${item.name}, Rs ${item.line_total}`;
    row.append(text);
    if (item.mine) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "secondary";
      remove.textContent = "Remove";
      remove.addEventListener("click", () => act(() => call("DELETE", `/api/groups/${code}/items/${item.id}`)));
      row.append(remove);
    }
    return row;
  });
  $("group-list").replaceChildren(...rows);
  $("group-total").textContent = group.items.length ? `Total so far: Rs ${group.total}` : "Nothing added yet.";
  $("group-total").className = group.items.length ? "cart-total" : "muted";
}

function ended(error) {
  clearInterval(polling);
  $("join-form").hidden = true;
  $("menu-card").hidden = true;
  say(error.message, "error");
}

async function act(task) {
  try {
    say("");
    showList(await task());
  } catch (error) {
    if (error.status === 404 || error.status === 410) ended(error);
    else say(error.message, "error");
  }
}

async function showJoinForm() {
  const options = await call("GET", "/api/options");
  $("join-diet").replaceChildren(...["nonveg", ...options.diets.filter((d) => d !== "nonveg")].map((diet) => {
    const option = document.createElement("option");
    option.value = diet;
    option.textContent = DIET_NAMES[diet] || diet;
    return option;
  }));
  $("join-allergens").replaceChildren(...options.allergens.map((allergen) => {
    const label = document.createElement("label");
    label.className = "toggle";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.name = "allergen";
    box.value = allergen;
    const chip = document.createElement("span");
    const text = allergen.replace("_", " ");
    chip.textContent = text[0].toUpperCase() + text.slice(1);  // "tree_nut" -> "Tree nut"
    label.append(box, chip);
    return label;
  }));
  $("join-form").hidden = false;
}

async function showMenu() {
  const menu = await call("GET", `/api/groups/${code}/menu`);
  $("menu-list").replaceChildren(...menu.dishes.map((dish) => {
    const row = document.createElement("li");
    const name = document.createElement("span");
    name.className = "dish";
    name.textContent = `${dish.name}, Rs ${dish.price}`;
    const dot = document.createElement("span");
    dot.className = `food-dot ${dish.veg_type}`;
    dot.setAttribute("aria-label", dish.veg_type);
    const quantity = document.createElement("input");
    quantity.type = "number";
    quantity.min = "1";
    quantity.max = "50";
    quantity.value = "1";
    quantity.setAttribute("aria-label", `How many ${dish.name}`);
    const add = document.createElement("button");
    add.type = "button";
    add.className = "secondary";
    add.textContent = "Add";
    add.addEventListener("click", () => act(() => call("POST", `/api/groups/${code}/items`,
      { dish_id: dish.id, quantity: Number(quantity.value) || 1 })));
    const controls = document.createElement("span");  // how many and Add stay together, on the right
    controls.className = "group-add";
    controls.append(quantity, add);
    row.append(dot, name, controls);
    return row;
  }));
  $("menu-empty").hidden = menu.dishes.length > 0;
  $("menu-card").hidden = false;
}

$("join-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const allergens = [...document.querySelectorAll("input[name=allergen]:checked")].map((box) => box.value);
  try {
    const joined = await call("POST", `/api/groups/${code}/join`,
      { name: $("join-name").value, diet: $("join-diet").value, allergens });
    guestToken = joined.guest_token;
    sessionStorage.setItem(KEY, guestToken);
    $("join-form").hidden = true;
    say(`Joined as ${joined.name}.`);
    await showMenu();
  } catch (error) {
    if (error.status === 404 || error.status === 410) ended(error);
    else say(error.message, "error");
  }
});

async function start() {
  try {
    showList(await call("GET", `/api/groups/${code}`));
  } catch (error) {
    ended(error);
    return;
  }
  if (guestToken) {
    try {
      await showMenu();
    } catch {  // an old token for this group: join again
      guestToken = null;
      sessionStorage.removeItem(KEY);
    }
  }
  if (!guestToken) await showJoinForm();
  polling = setInterval(() => act(() => call("GET", `/api/groups/${code}`)), 5000);
}

start();
