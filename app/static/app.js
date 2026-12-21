// Twiggy Genie web page. Plain JavaScript, no framework.
// Rule: server data goes on the page only with textContent, never as HTML.

const $ = (id) => document.getElementById(id);

let token = localStorage.getItem("token");  // the login token, sent as "Authorization: Bearer"
let conversationId = newId();                // the chat (next step) uses this; a new one forgets the old chat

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

async function api(method, path, body) {
  const headers = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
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
  if (!response.ok) throw new Error(errorText(data));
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
    conversationId = newId();  // a new chat, so Genie does not pass the old allergy to its tools again
    say(message, `Removed ${text}. Your next chat with Genie starts fresh.`, "success");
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
  $("auth").hidden = true;
  $("home").hidden = false;
  $("user-bar").hidden = false;
}

function forgetLogin() {
  token = null;
  localStorage.removeItem("token");
  conversationId = newId();
  showLoggedOut();
}

async function logIn(newToken) {
  token = newToken;
  localStorage.setItem("token", token);
  conversationId = newId();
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

$("profile-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  say(formMessage(form), "");
  withBusy(form.querySelector("[type=submit]"), "Saving…", async () => {
    try {
      showProfile(await api("PUT", "/api/profile", readProfile(form)));
      say(formMessage(form), "Saved", "success");
    } catch (error) {
      say(formMessage(form), error.message, "error");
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

// ---------- start ----------

async function start() {
  const options = await api("GET", "/api/options");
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
