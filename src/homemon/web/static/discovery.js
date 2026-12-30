"use strict";
(() => {
  const el = id => document.getElementById(id);
  const first = el("first-role");
  const discovery = el("discovery");
  const status = el("discovery-status");
  let setupKey = "";
  const supplied = new URLSearchParams(location.hash.slice(1)).get("setup");
  try {
    if (supplied && /^[a-f0-9]{64}$/.test(supplied)) sessionStorage.setItem("homemon-setup", supplied);
    setupKey = sessionStorage.getItem("homemon-setup") || supplied || "";
  } catch { setupKey = supplied || ""; }
  if (supplied) history.replaceState(null, "", location.pathname);
  el("choose-device").onclick = () => { el("device-role-help").hidden = false; };
  el("pair-unlock").hidden = Boolean(setupKey);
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
        approve.disabled = !setupKey;
        approve.onclick = async () => {
          approve.disabled = true;
          try {
            await request("/data/pairings/" + device.id + "/approve", {
              method: "POST", headers: {"X-HomeMon-Setup": setupKey},
            });
            await scan();
            status.textContent = "Approved. The device will start sending readings.";
          } catch (error) {
            status.textContent = error.message === "401" ? "Open the private link from ./start dashboard." : "Could not approve. Check that the pairing page is still open.";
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
    el("pair-url").value = "Start HomeMon in LAN mode to get a connection code.";
    try {
      const link = await request("/data/pairing-link");
      if (link.url && /^[a-f0-9]{64}$/.test(link.ca_sha256)) {
        el("pair-url").value = new URL(link.url).origin + " " + link.ca_sha256;
      }
    } catch { /* loopback fallback */ }
    if (discovery.open) await scan();
  };
  el("copy-pair-code").onclick = async () => {
    const field = el("pair-url");
    if (!field.value.startsWith("https://")) return;
    try {
      await navigator.clipboard.writeText(field.value);
      status.textContent = "Connection code copied.";
    } catch { field.select(); }
  };
  el("scan").onclick = scan;
  el("discovery-close").onclick = () => discovery.close();
})();
