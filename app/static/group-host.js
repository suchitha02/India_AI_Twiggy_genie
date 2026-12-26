// The host's side of a group order, in the cart card. The host starts it, shares the link,
// watches the list (polled every 4 seconds), removes items, and imports them into their cart.
// From there the normal preview, checklist and confirmation apply. textContent only.

const GROUP_KEY = "groupCode";
let groupPoll = null;

function groupSay(text, kind = "") { say($("group-message"), text, kind); }

function groupEnded(message) {
  clearInterval(groupPoll);
  groupPoll = null;
  sessionStorage.removeItem(GROUP_KEY);
  $("group-panel").hidden = true;
  $("group-pick").hidden = true;
  $("group-start").hidden = false;
  if (message) groupSay(message, "error");
}

function showGroup(group) {
  $("group-start").hidden = true;
  $("group-pick").hidden = true;
  $("group-panel").hidden = false;
  const minutes = Math.round(group.expires_in_seconds / 60);
  $("group-heading").textContent = `From ${group.restaurant.name} · link works for about ${minutes} min`;
  $("group-link").value = location.origin + group.link;
  $("group-items").replaceChildren(...group.items.map((item) => {
    const row = document.createElement("li");
    row.className = "group-row";
    const text = document.createElement("span");
    text.textContent = `${item.guest}: ${item.quantity} x ${item.name}, Rs ${item.line_total}`;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "secondary";
    remove.textContent = "Remove";
    remove.addEventListener("click", () => groupCall("DELETE", `/api/groups/${group.code}/items/${item.id}`));
    row.append(text, remove);
    return row;
  }));
  $("group-total").textContent = group.items.length
    ? `${group.items.length} ${group.items.length === 1 ? "item" : "items"}, Rs ${group.total}`
    : "Nobody has added anything yet.";
  $("group-import").disabled = !group.items.length || sending;
}

async function groupCall(method, path, body) {
  try {
    showGroup(await api(method, path, body));
  } catch (error) {
    groupEnded(error.message);
  }
}

function watchGroup(code) {
  sessionStorage.setItem(GROUP_KEY, code);
  clearInterval(groupPoll);
  groupPoll = setInterval(() => groupCall("GET", `/api/groups/${code}/host`), 4000);
}

async function createGroup(restaurantId) {
  groupSay("");
  try {
    const group = await api("POST", "/api/groups", restaurantId ? { restaurant_id: restaurantId } : {});
    showGroup(group);
    watchGroup(group.code);
  } catch (error) {
    groupSay(error.message, "error");
  }
}

$("group-start").addEventListener("click", async () => {
  groupSay("");
  try {
    const cart = await api("GET", "/api/cart");
    if (cart.restaurant_id) return createGroup(null);  // the cart's restaurant
    const restaurants = await api("GET", "/api/restaurants");
    if (!restaurants.length) return groupSay("No restaurant near you is open right now.", "error");
    $("group-restaurant").replaceChildren(...restaurants.map((restaurant) => {
      const option = document.createElement("option");
      option.value = restaurant.id;
      option.textContent = `${restaurant.name} (${restaurant.cuisine})`;
      return option;
    }));
    $("group-pick").hidden = false;
  } catch (error) {
    groupSay(error.message, "error");
  }
});

$("group-create").addEventListener("click", () => createGroup($("group-restaurant").value));

$("group-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("group-link").value);
    groupSay("Link copied.", "success");
  } catch {
    $("group-link").select();  // the browser refused: the link is selected to copy by hand
    groupSay("Select the link and copy it.");
  }
});

$("group-import").addEventListener("click", async () => {
  const code = sessionStorage.getItem(GROUP_KEY);
  if (!code || sending) return;
  await withBusy($("group-import"), "Adding…", async () => {
    try {
      const result = await api("POST", `/api/groups/${code}/import`);
      const lines = [];
      const count = result.added.length;
      if (count) lines.push(`Added ${count} ${count === 1 ? "item" : "items"} to your cart.`);
      for (const item of result.refused) lines.push(`Not added: ${item.name} (${item.guest}): ${item.why}`);
      groupSay(lines.join(" "), result.refused.length ? "error" : "success");
      await refreshCart();
      if (result.added.length) {
        markPreviewOutdated();  // the cart changed under any waiting preview
        $("group-review").hidden = false;
      }
      await groupCall("GET", `/api/groups/${code}/host`);
    } catch (error) {
      groupSay(error.message, "error");
    }
  });
});

$("group-review").addEventListener("click", () => {
  $("group-review").hidden = true;
  reviewOrder($("group-review"));  // the normal code-written preview, with its own Confirm button
});

if (token && sessionStorage.getItem(GROUP_KEY)) {  // a reloaded page keeps watching the group
  groupCall("GET", `/api/groups/${sessionStorage.getItem(GROUP_KEY)}/host`);
  watchGroup(sessionStorage.getItem(GROUP_KEY));
}
