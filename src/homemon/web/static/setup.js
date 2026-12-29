"use strict";
(() => {
  const element = id => document.getElementById(id);
  const dialog = element("setup");
  const form = element("enrollment");
  const result = element("setup-result");
  const status = element("setup-status");
  const tokenField = element("device-token");
  const command = element("setup-command");
  const quote = value => "'" + value.replaceAll("'", "'\\''") + "'";
  let generation = 0;
  function clear() {
    generation++;
    result.hidden = true;
    status.textContent = "";
    tokenField.value = "";
    command.value = "";
    form.elements.token.value = "";
    form.querySelector("button").disabled = false;
  }
  element("setup-open").onclick = () => dialog.showModal();
  element("setup-close").onclick = () => dialog.close();
  dialog.addEventListener("close", clear);
  element("setup-role").onchange = event => {
    clear();
    const sender = event.target.value === "device";
    element("setup-server").hidden = sender;
    element("setup-device").hidden = !sender;
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const data = new FormData(form);
    clear();
    const attempt = generation;
    try {
      const url = new URL(data.get("url"));
      const local = ["127.0.0.1", "localhost", "[::1]"].includes(url.hostname);
      if (!(url.protocol === "https:" || (local && url.protocol === "http:")) ||
          url.username || url.password || url.search || url.hash || url.pathname !== "/") {
        status.textContent = "Enter an HTTPS server address, or a loopback HTTP address for an SSH tunnel.";
        return;
      }
      form.querySelector("button").disabled = true;
      status.textContent = "Creating credentials…";
      const response = await fetch("/data/enrollment", {
        method: "POST",
        headers: {"Content-Type": "application/json", "X-HomeMon-Dashboard": "1", "Authorization": "Bearer " + data.get("token")},
        body: JSON.stringify({name: data.get("name").trim()}),
      });
      if (attempt !== generation) return;
      if (!response.ok) {
        status.textContent = response.status === 401 ? "The server admin token is incorrect." : "Enrollment failed. Check the server and device name.";
        return;
      }
      const device = await response.json();
      if (attempt !== generation) return;
      tokenField.value = device.token;
      command.value = [
        "make setup && (",
        "  umask 077",
        "  mkdir -p .secrets",
        "  export HOMEMON_URL=" + quote(url.origin),
        "  export HOMEMON_DEVICE_ID=" + quote(device.id),
        "  export HOMEMON_STATE=.secrets/agent-buffer.db",
        '  if [ -f homemon-ca.pem ]; then export SSL_CERT_FILE="$PWD/homemon-ca.pem"; fi',
        "  read -rsp 'Paste device token: ' HOMEMON_DEVICE_TOKEN && printf '\\n' &&",
        "    export HOMEMON_DEVICE_TOKEN && uv run --locked homemon agent",
        ")",
      ].join("\n");
      status.textContent = "Credentials created. Close this dialog after copying the device token.";
      result.hidden = false;
    } catch {
      if (attempt === generation) status.textContent = "Check the address and confirm the HomeMon server is reachable.";
    } finally {
      if (attempt === generation) form.querySelector("button").disabled = false;
    }
  };
  element("copy-command").onclick = async () => {
    try {
      await navigator.clipboard.writeText(command.value);
      status.textContent = "Setup command copied.";
    } catch {
      command.select();
      status.textContent = "Copy the selected command.";
    }
  };
})();
