// Twiggy Genie web page. Plain JavaScript, no framework.
// Rule: server data goes on the page only with textContent, never as HTML.

const $ = (id) => document.getElementById(id);

let token = localStorage.getItem("token");  // the login token, sent as "Authorization: Bearer"
let conversationId = newId();                // a new one starts a new chat, which Genie sees fresh
let sending = false;                         // true while Genie answers: one message at a time
let waitingPreview = null;                   // the preview card waiting for a yes: { card, button }

// Plain messages for the fields the server checks, instead of its technical wording.
const FIELD_HELP = {
  email: "Enter a valid email address, like name@example.com.",
  password: "Password must be at least 8 characters.",
  budget: "Budget must be a whole number above 0.",
  diet: "Choose a diet.",
  city: "Choose a city.",
};

// How each diet is written on its pill. The value sent to the server stays the same.
const DIET_NAMES = { veg: "Veg", jain: "Jain", eggetarian: "Eggetarian", nonveg: "Non-veg" };

function newId() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2);
}

function readable(allergen) {
  return allergen.replace("_", " ");  // "tree_nut" -> "tree nut"
}

function chipText(allergen) {
  const text = readable(allergen);
  return text[0].toUpperCase() + text.slice(1);  // "tree_nut" -> "Tree nut"
}

// ---------- talking to the server ----------

function jsonHeaders() {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

async function api(method, path, body) {
  const headers = jsonHeaders();
  let response;
  try {
    response = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  } catch {
    throw new Error("Could not reach the server. Check your connection and try again.");
  }
  const data = await response.json().catch(() => ({}));
  if (response.status === 401 && token) {  // the login ran out or was ended elsewhere
    forgetLogin();
    throw new Error("Please log in again.");
  }
  if (!response.ok) {
    const error = new Error(errorText(data));
    error.code = data.code;  // our rule's code, such as LOCATION_OUTSIDE_CITY (undefined for other errors)
    throw error;
  }
  return data;
}

// The server sends three kinds of error: our rules {code, message}, FastAPI {detail: "..."},
// and field checks {detail: [{loc, msg}, ...]}.
function errorText(data) {
  if (data.message) return data.message;
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail)) {
    return data.detail.map((problem) => {
      const field = problem.loc[problem.loc.length - 1];
      return FIELD_HELP[field] || `${field}: ${problem.msg}`;
    }).join(" ");
  }
  return "Something went wrong. Please try again.";
}

// kind is "error", "success" or "" (plain).
function say(message, text, kind = "") {
  message.textContent = text;
  message.classList.toggle("error", kind === "error");
  message.classList.toggle("success", kind === "success");
}

function formMessage(form) {
  return form.querySelector(".message");
}

// Show a button as busy while `task` runs, so it cannot be pressed twice.
async function withBusy(button, busyText, task) {
  const idleText = button.textContent;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  button.textContent = busyText;
  try {
    return await task();
  } finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
    button.textContent = idleText;
  }
}

// ---------- the profile fields (used by sign-up and by the profile form) ----------

function addProfileFields(form, options) {
  const fieldset = form.querySelector(".profile-fields");
  fieldset.append($("profile-template").content.cloneNode(true));

  // Diet: one radio button per diet, shown as a pill. form.diet.value reads and sets it.
  const pills = fieldset.querySelector(".pills");
  options.diets.forEach((diet, index) => {
    pills.append(choice("radio", "diet", diet, DIET_NAMES[diet] || diet, index === 0));
  });

  // Allergies: one checkbox per allergen, shown as a chip that toggles.
  const chips = fieldset.querySelector(".toggles");
  for (const allergen of options.allergens) {
    chips.append(choice("checkbox", "allergen", allergen, chipText(allergen), false));
  }

  fillSelect(fieldset.querySelector("[name=city]"), options.cities);
}

// A real radio button or checkbox, with the text you see in a span next to it.
function choice(type, name, value, text, checked) {
  const label = document.createElement("label");
  const input = document.createElement("input");
  input.type = type;
  input.name = name;
  input.value = value;
  input.checked = checked;
  const span = document.createElement("span");
  span.textContent = text;
  label.append(input, span);
  return label;
}

function fillSelect(select, values) {
  for (const value of values) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    select.append(option);
  }
}

function readProfile(form) {
  return {
    diet: form.diet.value,
    allergens: [...form.querySelectorAll("[name=allergen]:checked")].map((box) => box.value),
    city: form.city.value,
    budget: Number(form.budget.value),
    address: form.address.value.trim(),
  };
}

function showProfile(profile) {
  loadBrowse();  // a new city, diet or allergy changes which restaurants fit
  showLocation(profile);
  const form = $("profile-form");
  $("user-email").textContent = profile.email || "Signed in";
  form.diet.value = profile.diet;
  form.city.value = profile.city;
  form.budget.value = profile.budget;
  form.address.value = profile.address;
  for (const box of form.querySelectorAll("[name=allergen]")) {
    box.checked = profile.allergens.includes(box.value);
  }
  showChatAllergens(profile.chat_allergens);
}

function showChatAllergens(names) {
  const list = $("chat-allergens");
  list.replaceChildren();
  if (names.length === 0) {
    const empty = document.createElement("li");
    empty.className = "empty";
    empty.textContent = "Nothing added in chat. Your profile allergies above still apply.";
    list.append(empty);
  }
  for (const name of names) {
    const item = document.createElement("li");
    const chip = document.createElement("span");
    chip.textContent = chipText(name);
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "remove";
    remove.textContent = "×";
    remove.setAttribute("aria-label", `Remove ${readable(name)}`);
    remove.addEventListener("click", () => removeChatAllergen(name, remove));
    chip.append(remove);
    item.append(chip);
    list.append(item);
  }
}

async function removeChatAllergen(name, button) {
  const text = readable(name);
  if (!confirm(`Remove ${text}? Genie will be able to suggest dishes with ${text} again.`)) return;
  const message = $("chat-allergens-message");
  button.disabled = true;
  try {
    const profile = await api("DELETE", `/api/profile/chat-allergens/${encodeURIComponent(name)}`);
    showChatAllergens(profile.chat_allergens);
    startNewChat();  // a new chat, so Genie does not pass the old allergy to its tools again
    resumeTracking();
    say(message, `Removed ${text}. Started a new chat, so Genie forgets it.`, "success");
  } catch (error) {
    button.disabled = false;
    say(message, error.message, "error");
  }
}

// ---------- logged in or out ----------

function showLoggedOut() {
  $("home").hidden = true;
  $("user-bar").hidden = true;
  $("auth").hidden = false;
}

async function showLoggedIn() {
  showProfile(await api("GET", "/api/profile"));
  await api("DELETE", "/api/cart/limit");  // a reloaded page starts a new chat: forget the old chat's limit
  await refreshCart();
  resumeTracking();  // not awaited: the page does not wait for it
  $("auth").hidden = true;
  $("home").hidden = false;
  $("user-bar").hidden = false;
}

function forgetLogin() {
  token = null;
  localStorage.removeItem("token");
  startNewChat();
  showLoggedOut();
}

async function logIn(newToken) {
  token = newToken;
  localStorage.setItem("token", token);
  startNewChat();
  await showLoggedIn();
}

// ---------- Log in / Sign up tabs ----------

function showTab(name) {
  for (const tab of ["login", "signup"]) {
    $(`tab-${tab}`).setAttribute("aria-selected", String(tab === name));
    $(`${tab}-form`).hidden = tab !== name;
  }
}

$("tab-login").addEventListener("click", () => showTab("login"));
$("tab-signup").addEventListener("click", () => showTab("signup"));

// ---------- the forms ----------

$("login-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  say(formMessage(form), "");
  withBusy(form.querySelector("[type=submit]"), "Logging in…", async () => {
    try {
      const { token: newToken } = await api("POST", "/api/login",
        { email: form.email.value.trim(), password: form.password.value });
      form.reset();
      await logIn(newToken);
    } catch (error) {
      say(formMessage(form), error.message, "error");
    }
  });
});

$("signup-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  say(formMessage(form), "");
  withBusy(form.querySelector("[type=submit]"), "Creating account…", async () => {
    try {
      const { token: newToken } = await api("POST", "/api/signup",
        { email: form.email.value.trim(), password: form.password.value, ...readProfile(form) });
      form.reset();
      await logIn(newToken);
    } catch (error) {
      say(formMessage(form), error.message, "error");
    }
  });
});

// ---------- delivery spot for the ETA ----------
// The user picks where delivery times are measured from: the city centre, one of the city's
// areas (also picked when the typed address names one), or their own position from the browser.
// Nothing is sent anywhere else, and the choice is saved only when the user presses Save profile.
// The server checks it and never sends the exact spot back: only the area name or "own".

let AREAS = {};          // city -> area names, from /api/options
let newLocation = null;  // {lat, lng} the browser found, not saved yet

function addOption(select, value, text) {
  const option = document.createElement("option");
  option.value = value;
  option.textContent = text;
  select.append(option);
}

// The dropdown: "Centre of <city>", the city's areas, and "My location" when there is one.
function fillAreas(city, chosen, withOwn) {
  const pick = $("area-pick");
  pick.replaceChildren();
  addOption(pick, "", `Centre of ${city}`);
  for (const name of AREAS[city] || []) addOption(pick, name, name);
  if (withOwn) addOption(pick, "own", "My location");
  pick.value = chosen;
}

function showLocation(profile) {
  newLocation = null;
  fillAreas(profile.city, profile.own_location ? "own" : (profile.area || ""), profile.own_location);
  $("location-note").textContent = "";
}

$("use-location").addEventListener("click", () => {
  const note = $("location-note");
  if (!navigator.geolocation) {
    note.textContent = "This browser cannot share your location. Pick your area instead.";
    return;
  }
  note.textContent = "Finding your location…";
  navigator.geolocation.getCurrentPosition(
    (position) => {
      // Rounded to 3 decimals (about 100 m): close enough for a delivery time.
      newLocation = { lat: Number(position.coords.latitude.toFixed(3)),
                      lng: Number(position.coords.longitude.toFixed(3)) };
      const pick = $("area-pick");
      if (![...pick.options].some((option) => option.value === "own")) addOption(pick, "own", "My location");
      pick.value = "own";
      note.textContent = "Location found. Press Save profile to use it.";
    },
    () => { note.textContent = "Location not shared. Pick your area instead."; },
    { timeout: 10000 },
  );
});

// A new city has its own areas; a position found for the old city no longer applies.
$("profile-form").addEventListener("change", (event) => {
  if (event.target.name !== "city") return;
  newLocation = null;
  fillAreas(event.target.value, "", false);
  $("location-note").textContent = "";
});

// Typing an address that names one of the city's areas picks that area.
$("profile-form").addEventListener("input", (event) => {
  if (event.target.name !== "address") return;
  const typed = event.target.value.toLowerCase();
  const city = event.currentTarget.city.value;
  const area = (AREAS[city] || []).find((name) => typed.includes(name.toLowerCase()));
  if (area && $("area-pick").value !== area) {
    $("area-pick").value = area;
    $("location-note").textContent = `Area picked from your address: ${area}.`;
  }
});

function locationFields() {
  const picked = $("area-pick").value;
  if (picked === "own") return newLocation || {};  // the new position, or nothing: keep the saved one
  if (picked === "") return { use_city_centre: true };
  return { area: picked };
}

$("profile-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  say(formMessage(form), "");
  withBusy(form.querySelector("[type=submit]"), "Saving…", async () => {
    try {
      showProfile(await api("PUT", "/api/profile", { ...readProfile(form), ...locationFields() }));
      say(formMessage(form), "Saved", "success");
    } catch (error) {
      say(formMessage(form), error.message, "error");
      if (error.code === "LOCATION_OUTSIDE_CITY") {
        newLocation = null;  // drop it, so the next save keeps the rest of the profile
        fillAreas(form.city.value, "", false);
        $("location-note").textContent = "Your location was not used. Pick your area, or press Save " +
          "profile again to measure from the city centre.";
      }
    }
  });
});

// Editing again hides the old "Saved", so it always describes what is on screen.
$("profile-form").addEventListener("input", (event) => say(formMessage(event.currentTarget), ""));

$("logout").addEventListener("click", () => {
  withBusy($("logout"), "Logging out…", async () => {
    try {
      await api("POST", "/api/logout");  // ends the token on the server too
    } catch {
      // Still log out on this device, even if the server could not be reached.
    }
    forgetLogin();
  });
});

// ---------- the cart panel ----------

// Draw the cart from the server's cart view. Buttons are off while Genie answers.
function showCart(cart) {
  const empty = cart.lines.length === 0;
  $("cart-empty").hidden = !empty;
  $("clear-cart").hidden = empty;
  $("cart-restaurant").hidden = empty;
  $("cart-total").hidden = empty;
  $("cart-restaurant").textContent = empty ? "" : `From ${cart.restaurant_name}`;
  $("cart-total").textContent = `Total Rs ${cart.total}`;
  $("cart-limit").hidden = cart.max_total === null;
  $("cart-limit").textContent = `Your limit for this order: Rs ${cart.max_total}`;
  $("cart-lines").replaceChildren(...cart.lines.map(cartLine));
  $("cart-warnings").replaceChildren(...cart.warnings.map((warning) => {
    const item = document.createElement("li");
    item.textContent = warning;
    return item;
  }));
  setCartDisabled(sending);
}

// One dish: name and price, then − quantity +, then the line total.
function cartLine(line) {
  const item = document.createElement("li");
  item.className = "cart-line";

  const name = document.createElement("span");
  name.className = "name";
  const price = document.createElement("span");
  price.className = "price";
  price.textContent = `Rs ${line.unit_price} each`;
  name.append(line.name, price);

  const stepper = document.createElement("span");
  stepper.className = "stepper";
  const count = document.createElement("output");
  count.textContent = line.quantity;
  stepper.append(
    cartButton("−", `One less ${line.name}`, line.dish_id, line.quantity - 1),  // 0 removes it
    count,
    cartButton("+", `One more ${line.name}`, line.dish_id, line.quantity + 1),
  );

  const total = document.createElement("span");
  total.className = "line-total";
  total.textContent = `Rs ${line.line_total}`;
  item.append(name, stepper, total);
  return item;
}

function cartButton(text, label, dishId, quantity) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "secondary";
  button.textContent = text;
  button.setAttribute("aria-label", label);
  button.addEventListener("click", () => changeCart("PATCH", `/api/cart/items/${encodeURIComponent(dishId)}`, { quantity }));
  return button;
}

function setCartDisabled(disabled) {
  for (const button of document.querySelectorAll(".cart button")) button.disabled = disabled;
}

async function refreshCart() {
  try {
    showCart(await api("GET", "/api/cart"));
  } catch (error) {
    say($("cart-message"), error.message, "error");
    setCartDisabled(sending);
  }
}

// A change made on the panel. It makes any waiting preview out of date (the server refuses
// to place it), so the Confirm buttons go off too.
async function changeCart(method, path, body) {
  if (sending) return;
  say($("cart-message"), "");
  setCartDisabled(true);
  try {
    showCart(await api(method, path, body));
    for (const button of document.querySelectorAll(".confirm-order")) button.disabled = true;
    markPreviewOutdated();
  } catch (error) {
    say($("cart-message"), error.message, "error");  // e.g. "Total would be Rs 816, above your limit of Rs 600"
    await refreshCart();
  }
}

$("clear-cart").addEventListener("click", () => changeCart("DELETE", "/api/cart"));

// The cart changed under a waiting preview: the server will refuse that preview, so the card
// says so and offers a fresh one. With no waiting preview, nothing changes here.
function markPreviewOutdated() {
  if (!waitingPreview) return;
  const { card, row } = waitingPreview;
  waitingPreview = null;
  card.classList.add("outdated");
  const note = document.createElement("p");
  note.className = "outdated-note";
  note.textContent = "Cart changed, this preview is out of date";
  card.append(note);
  const review = document.createElement("button");
  review.type = "button";
  review.className = "secondary review-order";
  review.textContent = "Review updated order";
  review.addEventListener("click", () => reviewOrder(review));
  row.querySelector(".muted").remove();  // "or type yes": a yes now gets a fresh preview instead
  row.append(review);  // the Confirm button stays, turned off
}

// ---------- chat with Genie ----------

// How the tool trace names who made each call.
const CALLED_BY = { model: "Genie", code: "our code" };

// Tools after which the cart panel is drawn again, while Genie is still answering.
const CART_CHANGERS = new Set(["add_to_cart", "update_cart_item", "remove_from_cart", "clear_cart", "place_order"]);

function startNewChat() {
  stopTracking();  // its order cards are cleared below
  conversationId = newId();
  waitingPreview = null;
  if (token) api("DELETE", "/api/cart/limit").catch(() => {});  // a price limit said in the old chat goes too
  $("chat-log").replaceChildren();
  $("chat-empty").hidden = false;
}

function scrollChat() {
  const log = $("chat-log");
  log.scrollTop = log.scrollHeight;
}

function addUserMessage(text) {
  const item = document.createElement("li");
  item.className = "msg msg-user";
  const bubble = document.createElement("p");
  bubble.className = "bubble";
  bubble.textContent = text;
  item.append(bubble);
  $("chat-log").append(item);
}

// Genie's turn: a tool trace that grows as tools run, then the reply.
function addGenieTurn() {
  const item = document.createElement("li");
  item.className = "msg msg-genie";

  const trace = document.createElement("details");  // closed: open it to see each tool call
  trace.className = "trace";
  trace.hidden = true;  // shown once the first tool runs
  const summary = document.createElement("summary");
  summary.textContent = "What Genie did";
  const tools = document.createElement("ul");
  trace.append(summary, tools);

  const bubble = document.createElement("div");
  bubble.className = "bubble";
  const text = document.createElement("p");
  text.className = "thinking";
  text.textContent = "Genie is thinking";
  bubble.append(text);

  item.append(bubble, trace);  // the trace sits under the message
  $("chat-log").append(item);
  return { item, trace, summary, tools, bubble, text };
}

function addToolCall(turn, call) {
  const line = document.createElement("li");
  line.className = call.ok ? "ok" : "refused";
  const name = document.createElement("code");
  name.textContent = call.tool;
  const who = document.createElement("span");
  who.className = "who";
  who.textContent = ` by ${CALLED_BY[call.by] || call.by}`;
  line.append(call.ok ? "✓ " : "✗ ", name, who);
  const args = JSON.stringify(call.args);
  if (args !== "{}") {
    const detail = document.createElement("span");
    detail.className = "args";
    detail.textContent = ` ${args.length > 80 ? args.slice(0, 77) + "…" : args}`;
    line.append(detail);
  }
  if (call.error) {
    const reason = document.createElement("span");
    reason.className = "reason";
    reason.textContent = ` ${call.error}`;
    line.append(reason);
  }
  turn.tools.append(line);
  turn.trace.hidden = false;
  scrollChat();
}

// The reply, options and preview are all plain text; options and the preview are written by
// our code on the server, line by line, so they keep their line breaks.
// The preview card shows the safety receipt as a checklist (below), so its text lines are left out.
function showReply(turn, answer) {
  turn.text.className = "";
  turn.text.textContent = answer.reply;
  if (window.voice) window.voice.speak(answer.reply);  // only the reply text, if "Read replies aloud" is on
  if (answer.option_details) turn.bubble.append(optionList(answer.option_details));
  for (const [field, className] of [["options", "options"], ["preview", "preview"]]) {
    if (field === "options" && answer.option_details) continue;  // shown as rows above
    if (answer[field]) {
      const block = document.createElement(field === "preview" ? "div" : "p");
      block.className = className;
      block.textContent = field === "preview" && answer.safety_checks
        ? withoutReceiptLines(answer.preview) : answer[field];
      turn.bubble.append(block);
      if (field === "preview" && answer.safety_checks) block.append(safetyChecklist(answer.safety_checks));
    }
  }
  if (answer.awaiting_yes && answer.preview_number) {
    const row = addConfirmButton(turn, answer.preview_number);
    waitingPreview = { card: turn.bubble.querySelector(".preview"), row };
  }
  finishTrace(turn);
  if (answer.order_id) trackOrder(answer.order_id);  // a live order card under this reply
}

// Genie's options, one row each: veg dot, name, restaurant, spice, price, rating and ETA.
// The fields come from the search results our code kept on the server.
const VEG_NAMES = { veg: "Veg", egg: "Contains egg", nonveg: "Non-veg" };

function optionList(options) {
  const box = document.createElement("div");
  box.className = "options-box";
  const list = document.createElement("ol");
  list.className = "option-list";
  for (const option of options) {
    const row = document.createElement("li");
    row.className = "option";
    const dot = document.createElement("span");
    dot.className = `food-dot ${option.veg_type}`;
    dot.title = VEG_NAMES[option.veg_type] || option.veg_type;
    dot.setAttribute("role", "img");
    dot.setAttribute("aria-label", dot.title);
    const name = document.createElement("span");
    name.className = "option-name";
    name.textContent = `${option.number}. ${option.name}`;
    const place = document.createElement("span");
    place.className = "option-place";
    place.textContent = option.restaurant_name;
    const meta = document.createElement("span");
    meta.className = "option-meta";
    for (const [text, label] of [
      [option.spice_level > 0 ? "🌶".repeat(option.spice_level) : "Not spicy", `Spice ${option.spice_level} of 5`],
      [`Rs ${option.price}`, "Price"],
      [`★ ${option.rating}`, "Rating"],
      [`${option.eta_minutes} min`, "Delivery time"]]) {
      const part = document.createElement("span");
      part.textContent = text;
      part.title = label;
      meta.append(part);
    }
    row.append(dot, name, place, meta);
    list.append(row);
  }
  const hint = document.createElement("p");
  hint.className = "muted option-hint";
  hint.textContent = "Reply with a number to choose one, or tell me what you would like instead.";
  box.append(list, hint);
  return box;
}

// Names for the receipt's checks, the same as Genie's preview text uses.
const CHECK_NAMES = { delivery_area: "Delivery area", restaurant_open: "Open now", allergens: "Allergens",
  diet: "Diet", limit: "Limit", eta: "Delivery time", second_yes: "Confirmation",
  cross_contamination: "Kitchen" };
const CHECK_MARKS = { pass: "\u2713", fail: "\u2717", info: "i" };

// Genie's preview text lists the receipt under "Safety checks:", one "[status] ..." line each.
function withoutReceiptLines(text) {
  return text.split("\n")
    .filter((line) => line.trim() !== "Safety checks:" && !/^\s+\[(pass|fail|info)\] /.test(line))
    .join("\n");
}

// One row per check: a mark (pass, fail or info) and the reason, as plain text.
function safetyChecklist(checks) {
  const list = document.createElement("ul");
  list.className = "safety-checks";
  list.setAttribute("aria-label", "Safety checks");
  for (const item of checks) {
    const row = document.createElement("li");
    row.className = `check-${item.status}`;
    const mark = document.createElement("span");
    mark.className = "check-mark";
    mark.textContent = CHECK_MARKS[item.status] || "?";
    mark.title = item.status;
    mark.setAttribute("aria-label", item.status);
    const reason = document.createElement("span");
    reason.textContent = `${CHECK_NAMES[item.check] || item.check}: ${item.why}`;
    row.append(mark, reason);
    list.append(row);
  }
  return list;
}

function addConfirmButton(turn, previewNumber) {
  const row = document.createElement("div");
  row.className = "confirm-row";
  const button = document.createElement("button");
  button.type = "button";
  button.className = "primary confirm-order";
  button.textContent = "Confirm order";
  button.addEventListener("click", () => confirmOrder(previewNumber, button));
  const hint = document.createElement("span");
  hint.className = "muted";
  hint.textContent = "or type yes";
  row.append(button, hint);
  turn.bubble.append(row);
  return row;
}

function showChatError(turn, message) {
  turn.text.className = "error";
  turn.text.textContent = message;
  finishTrace(turn);
}

// After the reply: no tools, no trace. Otherwise it stays closed, with the number of tool calls.
function finishTrace(turn) {
  const count = turn.tools.children.length;
  if (count === 0) return turn.trace.remove();
  turn.summary.textContent = `What Genie did (${count} tool ${count === 1 ? "call" : "calls"})`;
  scrollChat();
}

// Read server-sent events: blocks of "event: x" and "data: {...}" lines, ended by a blank line.
async function readEvents(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    let end;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const fields = {};
      for (const line of block.split("\n")) {
        const colon = line.indexOf(": ");
        if (colon > 0) fields[line.slice(0, colon)] = line.slice(colon + 2);
      }
      if (fields.event && fields.data) onEvent(fields.event, JSON.parse(fields.data));
    }
  }
}

// POST to a chat endpoint. Returns the response, or throws an Error with a message for the user.
async function postTurn(path, body) {
  let response;
  try {
    response = await fetch(path, { method: "POST", headers: jsonHeaders(), body: JSON.stringify(body) });
  } catch {
    throw new Error("Could not reach the server. Check your connection and try again.");
  }
  if (response.status === 401) {
    forgetLogin();
    throw new Error("Please log in again.");
  }
  if (!response.ok) throw new Error(errorText(await response.json().catch(() => ({}))));
  return response;
}

// One turn at a time: while Genie answers, Send, New chat and every Confirm button are off.
// `request(turn)` does the talking; `busyButton` shows the spinner.
async function runTurn(userText, busyButton, busyText, request) {
  if (sending) return;
  sending = true;
  const input = $("chat-input");
  const confirms = [...document.querySelectorAll(".confirm-order")];
  for (const button of confirms) button.disabled = true;  // a new turn makes every old preview stale
  waitingPreview = null;  // only this turn's reply can leave a preview waiting
  input.disabled = true;
  $("new-chat").disabled = true;
  setCartDisabled(true);
  say($("cart-message"), "");
  $("chat-empty").hidden = true;
  addUserMessage(userText);
  const turn = addGenieTurn();
  scrollChat();

  await withBusy(busyButton, busyText, async () => {
    try {
      await request(turn);
    } catch (error) {
      showChatError(turn, error.message);
    }
  });

  for (const button of confirms) button.disabled = true;  // withBusy turned the pressed one back on
  sending = false;
  await refreshCart();  // also turns the cart buttons back on
  input.disabled = false;
  $("new-chat").disabled = false;
  input.focus();
}

function sendChat(text) {
  if (!text) return;
  $("chat-input").value = "";
  const send = $("chat-form").querySelector("[type=submit]");
  return runTurn(text, send, "Wait…", async (turn) => {  // "Wait…" is short: it fits on phones
    const response = await postTurn("/api/genie/chat/stream",
      { conversation_id: conversationId, message: text, language: replyLanguage() });
    let replied = false;
    await readEvents(response, (event, data) => {
      if (event === "tool") {
        addToolCall(turn, data);
        if (data.ok && CART_CHANGERS.has(data.tool)) refreshCart();  // the panel follows live
      }
      if (event === "reply") {
        showReply(turn, data);
        replied = true;
      }
    });
    if (!replied) throw new Error("The reply was cut off. Please try again.");
  });
}

// The Confirm button: our code places the order, the same way as typing yes. The server
// refuses a button whose preview is no longer the one waiting.
function confirmOrder(previewNumber, button) {
  return runTurn("Confirm order", button, "Placing…", async (turn) => {
    const response = await postTurn("/api/genie/confirm",
      { conversation_id: conversationId, preview_number: previewNumber });
    const answer = await response.json();
    for (const call of answer.tool_calls) addToolCall(turn, call);
    showReply(turn, answer);
  });
}

// "Review updated order": our code previews the cart as it is now; the model is not asked.
async function reviewOrder(button) {
  await runTurn("Review updated order", button, "Checking…", async (turn) => {
    const response = await postTurn("/api/genie/review", { conversation_id: conversationId });
    const answer = await response.json();
    for (const call of answer.tool_calls) addToolCall(turn, call);
    showReply(turn, answer);
  });
  if (waitingPreview) button.disabled = true;  // done: the fresh preview below has its own Confirm
}

$("chat-form").addEventListener("submit", (event) => {
  event.preventDefault();
  sendChat($("chat-input").value.trim());
});

for (const button of document.querySelectorAll(".suggestion")) {
  button.addEventListener("click", () => sendChat(button.textContent));
}

$("new-chat").addEventListener("click", () => {
  startNewChat();
  resumeTracking();
  $("chat-input").focus();
});

// ---------- the landing page (signed out) ----------

// The connect box shows this server's real address, so it can be copied as it is.
function showConnectBox() {
  const origin = window.location.origin;
  $("mcp-url").textContent = `${origin}/mcp`;
  $("token-example").textContent =
    `curl -X POST ${origin}/api/eval/token -H "Content-Type: application/json" \\\n` +
    `  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'`;
}

// "Try Genie": the sign-up form, ready to type in.
$("try-genie").addEventListener("click", () => {
  showTab("signup");
  $("signup-form").scrollIntoView({ behavior: "smooth", block: "center" });
  $("signup-form").email.focus({ preventScroll: true });
});

// ---------- the language picker ----------
// A stored preference. It sets the chip texts, the voice language (voice.js reads it) and the
// reply language Genie uses when a message gives no clear sign; Genie's code decides otherwise.
// Hindi replies are Hinglish (Roman script); only the voice changes to hi-IN.

const CHIPS = {
  english: ["Something spicy under Rs 300", "A light lunch, ready in 30 minutes", "What's good right now?"],
  hinglish: ["Kuch teekha 300 ke andar", "Halka lunch, 30 minute mein", "Aaj kya khaun?"],
};

function language() {
  return $("language-pick").value;  // english, hinglish or hindi
}

function replyLanguage() {
  return language() === "english" ? "english" : "hinglish";
}

function showLanguage() {
  const texts = CHIPS[replyLanguage()];
  document.querySelectorAll(".suggestion").forEach((chip, index) => { chip.textContent = texts[index]; });
  $("voice-lang-note").textContent = language() === "hindi"
    ? "Voice: Hindi (hi-IN), from the Language choice above."
    : "Voice: English and Hinglish (en-IN), from the Language choice above.";
}

if (["english", "hinglish", "hindi"].includes(localStorage.getItem("language"))) {
  $("language-pick").value = localStorage.getItem("language");
}
showLanguage();
$("language-pick").addEventListener("change", () => {
  localStorage.setItem("language", language());
  showLanguage();
});

// ---------- browse restaurants ----------
// Closed by default. Opening it lists the open restaurants the search finds for this user
// (city, diet and allergies), read again each time it opens and after every profile change.
// To order, the user asks Genie.

$("browse").addEventListener("toggle", loadBrowse);

async function loadBrowse() {
  if (!$("browse").open) return;
  const list = $("browse-list");
  say($("browse-message"), "Loading…");
  try {
    const restaurants = await api("GET", "/api/restaurants");
    list.replaceChildren(...restaurants.map(browseRow));
    say($("browse-message"), restaurants.length ? "" : "No restaurant fits your profile right now.");
  } catch (error) {
    list.replaceChildren();
    say($("browse-message"), error.message, "error");
  }
}

function browseRow(restaurant) {
  const item = document.createElement("li");
  item.className = "browse-row";
  const name = document.createElement("span");
  name.className = "browse-name";
  name.textContent = restaurant.name;
  const details = document.createElement("span");
  details.className = "muted";
  details.textContent = `${restaurant.cuisine} · ★ ${restaurant.rating}`;
  item.append(name, details);
  return item;
}

// ---------- live order tracking ----------

const STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const FINAL = ["DELIVERED", "CANCELLED"];  // the status never changes again
const STATUS_NAMES = {
  PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "Out for delivery", DELIVERED: "Delivered", CANCELLED: "Cancelled",
};
const tracking = new Map();  // order id -> the AbortController that stops its stream

function stopTracking() {
  for (const controller of tracking.values()) controller.abort();
  tracking.clear();
}

// After login, a refresh or a new chat: a live card in the chat for every order still on its
// way. A delivered or cancelled order is never a chat card: the newest one is a line in the cart panel.
async function resumeTracking() {
  let orders;
  try {
    orders = await api("GET", "/api/orders");  // newest first
  } catch {
    return;  // the chat works without tracking
  }
  showLastOrder(orders.find((order) => FINAL.includes(order.status)));
  const active = orders.filter((order) => !FINAL.includes(order.status));
  for (const order of active.reverse()) trackOrder(order.order_id);  // newest card at the bottom
}

// "Last order: TW..., Cancelled, Rs 286" in the cart panel; hidden when there is none.
function showLastOrder(order) {
  const line = $("last-order");
  line.hidden = !order;
  if (order) line.textContent = `Last order: ${order.order_id}, ${STATUS_NAMES[order.status]}, Rs ${order.total}`;
}

// Show an order card and keep it up to date from the server's stream. We use fetch, not
// EventSource, because the stream needs the Authorization header.
async function trackOrder(orderId) {
  if (tracking.has(orderId)) return;  // already has a card
  const controller = new AbortController();
  tracking.set(orderId, controller);
  const card = addOrderCard(orderId);
  let status = null;
  while (!controller.signal.aborted) {
    try {
      const response = await fetch(`/api/orders/${encodeURIComponent(orderId)}/stream`,
        { headers: jsonHeaders(), signal: controller.signal });
      if (response.status === 401) return forgetLogin();
      if (!response.ok) {  // e.g. not this user's order: trying again will not help
        say(card.message, errorText(await response.json().catch(() => ({}))), "error");
        break;
      }
      say(card.message, "");
      await readEvents(response, (event, order) => {
        if (event !== "status") return;
        status = order.status;
        showOrder(card, order);
      });
    } catch {
      if (controller.signal.aborted) return;  // a new chat or logout stopped it
    }
    if (FINAL.includes(status)) break;  // the server closed the stream: nothing more will change
    say(card.message, "Lost the live connection. Trying again…");
    await new Promise((resolve) => setTimeout(resolve, 3000));
  }
  if (tracking.get(orderId) === controller) tracking.delete(orderId);
}

function addOrderCard(orderId) {
  const item = document.createElement("li");
  item.className = "msg msg-genie";
  const box = document.createElement("section");
  box.className = "order-card";
  box.setAttribute("aria-label", `Order ${orderId}`);

  const title = document.createElement("h3");
  title.textContent = `Order ${orderId}`;
  const status = document.createElement("p");
  status.className = "order-status";
  status.setAttribute("role", "status");  // screen readers announce each change
  status.textContent = "Connecting…";
  const steps = document.createElement("ol");
  steps.className = "order-steps";
  for (const stage of STAGES) {
    const step = document.createElement("li");
    step.textContent = STATUS_NAMES[stage];
    steps.append(step);
  }
  const eta = document.createElement("p");
  eta.className = "muted";
  const note = document.createElement("p");
  note.className = "muted small";
  note.textContent = "Demo simulation: each stage advances every minute";
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "secondary";
  cancel.textContent = "Cancel order";
  cancel.hidden = true;
  const message = document.createElement("p");
  message.className = "message";

  box.append(title, status, steps, eta, note, cancel, message);
  item.append(box);
  $("chat-log").append(item);
  scrollChat();
  const card = { item, status, steps, eta, cancel, message };
  cancel.addEventListener("click", () => cancelOrder(orderId, card));
  return card;
}

function showOrder(card, order) {
  if (FINAL.includes(order.status)) {  // delivered or cancelled: it leaves the chat for the cart panel
    card.item.remove();
    showLastOrder(order);
    return;
  }
  if (order.status !== card.shown) say(card.message, "");  // an old message no longer fits
  card.shown = order.status;
  card.status.textContent = STATUS_NAMES[order.status] || order.status;
  const reached = STAGES.indexOf(order.status);
  [...card.steps.children].forEach((step, index) => {
    step.classList.toggle("done", index <= reached);
    if (index === reached) step.setAttribute("aria-current", "step");
    else step.removeAttribute("aria-current");
  });
  card.eta.textContent =
    `Estimated delivery: about ${order.eta_minutes} minutes after ordering (quoted at checkout). Total Rs ${order.total}.`;
  card.cancel.hidden = !order.can_cancel;  // only while cancelling is allowed
}

function cancelOrder(orderId, card) {
  say(card.message, "");
  withBusy(card.cancel, "Cancelling…", async () => {
    try {
      showOrder(card, await api("POST", `/api/orders/${encodeURIComponent(orderId)}/cancel`));
      say($("cart-message"), `Order ${orderId} cancelled.`, "success");  // its card has left the chat
    } catch (error) {
      say(card.message, error.message, "error");  // e.g. "Too late to cancel: the order is already preparing."
    }
  });
}

// ---------- start ----------

async function start() {
  showConnectBox();
  const options = await api("GET", "/api/options");
  AREAS = options.areas;
  addProfileFields($("signup-form"), options);
  addProfileFields($("profile-form"), options);
  if (!token) return showLoggedOut();
  try {
    await showLoggedIn();
  } catch {
    showLoggedOut();
  }
}

start().catch((error) => {
  showLoggedOut();
  say(formMessage($("login-form")), error.message, "error");
});
