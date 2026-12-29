"use strict";
(() => {
  const form = document.getElementById("request-pairing");
  const status = document.getElementById("pair-status");
  const quote = value => "'" + value.replaceAll("'", "'\\''") + "'";
  async function send(path, body, ticket) {
    const headers = {"Content-Type": "application/json", "X-HomeMon-Dashboard": "1"};
    if (ticket) headers.Authorization = "Bearer " + ticket;
    const response = await fetch(path, {method: "POST", headers, body: JSON.stringify(body)});
    if (!response.ok) throw Error(response.status);
    return response.json();
  }
  form.addEventListener("submit", async event => {
    event.preventDefault();
    form.querySelector("button").disabled = true;
    try {
      const request = await send("/pair/request", {name: form.elements.name.value.trim()});
      status.textContent = "Leave this page open. On the main host, approve the device showing code " + request.id.slice(-6).toUpperCase() + ".";
      for (;;) {
        await new Promise(resolve => setTimeout(resolve, 2500));
        const result = await send("/pair/status/" + request.id, {}, request.ticket);
        if (result.status !== "approved") continue;
        document.getElementById("pair-command").value = "./join " + quote(location.origin) + " " + quote(result.id);
        document.getElementById("pair-token").value = result.token;
        document.getElementById("pair-result").hidden = false;
        status.textContent = "Approved. Start the agent using the command below.";
        form.hidden = true;
        break;
      }
    } catch {
      status.textContent = "Pairing expired or the server could not be reached. Try again.";
    } finally {
      form.querySelector("button").disabled = false;
    }
  });
})();
