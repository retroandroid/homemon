"use strict";
(() => {
  const el = id => document.getElementById(id);
  const first = el("first-role");
  const discovery = el("discovery");
  const status = el("discovery-status");
  function rememberHost() {
    try { localStorage.setItem("homemon-role-choice", "host"); } catch { /* optional storage */ }
    first.close();
  }
  let remembered = false;
  try { remembered = localStorage.getItem("homemon-role-choice") === "host"; } catch { /* optional storage */ }
  if (!remembered) first.showModal();
  el("choose-host").onclick = rememberHost;
  async function request(path, options = {}) {
    const response = await fetch(path, {...options, headers: {
      "X-HomeMon-Dashboard": "1", ...options.headers,
    }});
    if (!response.ok) throw Error(response.status);
    return response.json();
  }
  async function scan() {
    try {
      const waiting = await request("/data/pairings");
      const entries = waiting.map(device => {
        const row = document.createElement("div");
        const label = document.createElement("strong");
        label.textContent = device.name + " · " + device.id.slice(-6).toUpperCase();
        const approve = document.createElement("button");
        approve.textContent = "Approve";
        approve.onclick = async () => {
          approve.disabled = true;
          try {
            await request("/data/pairings/" + device.id + "/approve", {
              method: "POST", headers: {"Authorization": "Bearer " + el("pair-admin").value},
            });
            el("pair-admin").value = "";
            await scan();
            status.textContent = "Approved. The device can now start its agent.";
          } catch (error) {
            status.textContent = error.message === "401" ? "Enter the correct server admin token." : "Could not approve. Check that the pairing page is still open.";
          } finally {
            approve.disabled = false;
          }
        };
        row.append(label, approve);
        return row;
      });
      el("discovered").replaceChildren(...entries);
      status.textContent = entries.length ? "Approve the device you recognize." : "No devices are waiting.";
    } catch {
      status.textContent = "The HomeMon server could not be reached.";
    }
  }
  el("find-devices").onclick = async () => {
    discovery.showModal();
    el("pair-url").value = location.origin + "/pair";
    try {
      const link = await request("/data/pairing-link");
      if (link.url) el("pair-url").value = link.url;
    } catch { /* loopback fallback */ }
    if (discovery.open) await scan();
  };
  el("scan").onclick = scan;
  el("discovery-close").onclick = () => discovery.close();
  discovery.addEventListener("close", () => { el("pair-admin").value = ""; });
})();
