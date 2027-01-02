"use strict";
const $ = (id) => document.getElementById(id);
const deviceMenu = $("device");
const metricMenu = $("metric");
const subjectMenu = $("subject");
const chart = $("chart");
let latest = null;
let selected = "";
let history = [];
let historyDevice = "";
let busy = false;
let labels = new Map();
let inventory = [];
let routeKey = "";
let routeSubject = "";
let historyRequest = 0;
let historyPending = "";
const themePreference = matchMedia("(prefers-color-scheme: dark)");

function storedTheme() {
  try { return localStorage.getItem("homemon-theme"); }
  catch { return null; }
}

function applyTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("theme").textContent = dark ? "Light mode" : "Dark mode";
  $("theme").setAttribute("aria-pressed", String(dark));
}

applyTheme((storedTheme() || (themePreference.matches ? "dark" : "light")) === "dark");
$("theme").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme !== "dark";
  applyTheme(dark);
  try { localStorage.setItem("homemon-theme", dark ? "dark" : "light"); } catch { /* site storage disabled */ }
  draw();
});
themePreference.addEventListener("change", () => {
  if (!storedTheme()) { applyTheme(themePreference.matches); draw(); }
});
let animationFrame = 0;
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

function format(value, unit) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  if (unit === "bytes" || unit === "B/s") {
    const sizes = unit === "bytes" ? ["B", "KiB", "MiB", "GiB", "TiB"] : ["B/s", "KiB/s", "MiB/s", "GiB/s"];
    let i = 0;
    while (Math.abs(value) >= 1024 && i < sizes.length - 1) { value /= 1024; i++; }
    unit = sizes[i];
  }
  return `${new Intl.NumberFormat(undefined, {maximumFractionDigits: Math.abs(value) >= 100 ? 0 : 1}).format(value)}${unit === "%" ? "" : " "}${unit}`;
}

const pretty = (value) => value.replaceAll("_", " ").replace(/^./, (c) => c.toUpperCase());
const sensorNames = {
  edge: "GPU edge", junction: "GPU hotspot", mem: "GPU memory",
  SYSTIN: "System temperature", CPUTIN: "CPU socket sensor",
  lclk: "Memory clock", sclk: "Graphics clock",
  PCH_CHIP_TEMP: "Chipset temperature", PCH_CPU_TEMP: "Chipset CPU sensor",
  PCH_CHIP_CPU_MAX_TEMP: "Chipset CPU max sensor",
};

function sensorLabel(label, file) {
  if (Object.hasOwn(sensorNames, label)) return sensorNames[label];
  if (label !== file && !/^(temp|fan|in|curr|power|freq|energy|humidity)\d+$/.test(label)) return label;
  const m = file.match(/^(temp|fan|in|curr|power|freq|energy|humidity|pwm)(\d+)/);
  if (!m) return pretty(label);
  const names = {temp:"Temperature",fan:"Fan",in:"Voltage",curr:"Current",power:"Power",freq:"Clock",energy:"Energy",humidity:"Humidity",pwm:"Fan duty"};
  return `${names[m[1]]} ${m[2]}${file.endsWith("_average") ? " average" : ""}`;
}

const subjectTypes = {
  vm: {
    name: "Virtual machine", plural: "Virtual machines", icon: "VM",
    fields: {cpu:"CPU",rss:"Resident RAM",ram:"Assigned RAM",rx:"Adapter receive",tx:"Adapter transmit",read:"Disk reads",write:"Disk writes"},
    overview: [["Processor","cpu","CPU load · one host core = 100%"],["Resident RAM","rss","Memory used by the VM process"],["Disk reads","read","Read throughput"],["Adapter RX","rx","Received traffic"]],
  },
  docker: {
    name: "Docker container", plural: "Docker containers", icon: "CTR",
    fields: {cpu:"CPU",ram:"Memory used",ram_limit:"Memory limit",rx_total:"Received total",tx_total:"Sent total",read_total:"Block reads total",write_total:"Block writes total"},
    overview: [["Processor","cpu","Docker CPU usage"],["Memory used","ram","Docker memory usage"],["Received","rx_total","Network receive total"],["Block reads","read_total","Block I/O total"]],
  },
  pod: {
    name: "Kubernetes pod", plural: "Kubernetes pods", icon: "POD",
    fields: {cpu:"CPU",memory:"Working set",ready:"Ready containers",restarts:"Restarts"},
    overview: [["Processor","cpu","Average CPU usage"],["Memory","memory","Pod working set"],["Ready containers","ready","Application containers"],["Restarts","restarts","Application container restarts"]],
  },
};

function groups(sample) {
  const result = new Map();
  const specs = sample.specs || {};
  function group(id, title, icon, description = "", note = "No readable sensor exposed by this host.") {
    if (!result.has(id)) result.set(id, {id, title, icon, description, note, readings: []});
    return result.get(id);
  }
  const cpu = group("cpu", "Processor", "CPU", specs.cpu || "CPU cores and package");
  const board = group("board", "Motherboard", "MB", specs.motherboard || "Board, chipset and controller channels");
  const vrm = group("vrm", "Voltage regulators", "VRM", "Power delivery", "No channel explicitly identifies a VRM. Unlabeled board channels are listed under Motherboard.");
  const psu = group("psu", "Power supply", "PSU", "PSU telemetry and wall input", "No supported PSU sensor exposed. Wall input requires a separate meter.");
  const fans = group("fans", "Cooling", "FAN", "Board and chassis fans");
  const memory = group("memory", "Memory", "RAM", specs.ram_bytes ? format(Number(specs.ram_bytes), "bytes") + " installed" : "System RAM");
  const storage = group("storage", "Root filesystem", "FS", "Filesystem utilization");
  const other = () => group("other", "Other sensors", "I/O", "Thermal zones and auxiliary devices");
  for (const [key, raw] of Object.entries(sample.readings || {})) {
    let g, label;
    if (key.startsWith("sensor.")) {
      const match = key.match(/^sensor\.([^.]+)\.([^.]+)\.(.*)\.([^.]+)$/);
      if (!match) continue;
      const [, driver, chip, name, file] = match;
      label = sensorLabel(name, file);
      if (/vrm|vcore vr|voltage regulator/i.test(name)) g = vrm;
      else if (/^coretemp$|^k10temp$|^zenpower$|^peci/.test(driver)) g = cpu;
      else if (/^(amdgpu|nouveau|nvidia|i915|xe)$/.test(driver)) {
        const card = specs[`sensor.${driver}.${chip}`] || Object.keys(specs).find(k => /^gpu\.card\d+$/.test(k))?.split(".")[1] || chip;
        g = group("gpu:" + card, "Graphics · " + card, "GPU", specs["gpu." + card] || driver);
      } else if (/^(nvme|drivetemp)$/.test(driver)) {
        const disk = specs[`sensor.${driver}.${chip}`] || raw.source?.match(/\/(nvme\d+)(?:\/|$)/)?.[1] || chip;
        const block = specs["storage." + disk] ? disk : specs["storage." + disk + "n1"] ? disk + "n1" : disk;
        g = group("disk:" + block, "Storage · " + block, "SSD", specs["storage." + block]?.split(";")[0].replace("model=", "") || driver);
      } else if (/^(corsairpsu|pmbus|dps920ab|ucd9000|fsp3y|crps)/.test(driver)) {
        g = group("power:" + chip, "Power controller · " + driver, "PWR", chip);
      } else if (/^spd5118|^jc42/.test(driver)) {
        g = group("dimm:" + chip, "RAM module · " + chip, "DIMM", driver);
      } else if (driver === "thermal") {
        g = group("thermal", "System thermal zones", "TZ", "Kernel thermal zones");
      } else if (driver.startsWith("ucsi_source_psy_")) {
        const supply = driver.replaceAll("_", "-");
        g = group("supply:" + supply, "USB-C power", "USB", "USB-C connector telemetry");
      } else if (/^r8169|^igc|^mlx|^atl|^ixgbe|^iwlwifi/.test(driver)) {
        g = group("nic:" + chip, "Network controller", "NIC", driver);
      } else if (/^nct|^it87|^asus|^wmi|^gigabyte|^acpitz/.test(driver)) {
        g = raw.unit === "RPM" || raw.unit === "% duty" ? fans : board;
      } else {
        g = group("chip:" + chip, pretty(driver), "I/O", chip);
      }
    } else if (key.startsWith("cpu.")) {
      g = cpu;
      label = key.replace(/^cpu\./,"").replace(/^logical(\d+)\.utilization$/, "Logical CPU $1 · load");
      if (key === "cpu.power") label = "Package power";
    } else if (key.startsWith("board.") || key.startsWith("fans.") || key.startsWith("vrm.")) {
      g = {board, fans, vrm}[key.split(".")[0]];
      label = key.split(".").at(-1);
    } else if (key.startsWith("gpu.")) {
      const [, id, ...rest] = key.split(".");
      g = group("gpu:" + id, id.startsWith("card") ? "Graphics · " + id : "Graphics", "GPU", specs["gpu." + id] || "");
      label = rest.join(" ") || id;
    } else if (key.startsWith("memory.")) {
      g = memory; label = key.split(".").at(-1);
    } else if (key.startsWith("storage.root.")) {
      g = storage; label = key.endsWith(".free") ? "Free space" : "Space used";
    } else if (key.startsWith("storage.")) {
      const [, id, metric] = key.split(".");
      const description = specs["storage." + id]?.split(";")[0].replace("model=", "") || "";
      g = group("disk:" + id, "Storage · " + (id.startsWith("volume") || id.startsWith("sensor") || id === "hostio" ? description || id : id), "SSD", description);
      label = ({read_bytes_s:"Read throughput",write_bytes_s:"Write throughput",free:"Free space",utilization:"Space used"})[metric] || metric;
    } else if (key.startsWith("power.")) {
      g = psu; label = key === "power.wall" ? "Wall input" : key.split(".").at(-1);
    } else if (key.startsWith("supply.")) {
      const split = key.lastIndexOf(".");
      const id = key.slice(7, split);
      const title = id === "battery" ? "Battery" : id.startsWith("ucsi-") ? "USB-C power" : id;
      g = group("supply:" + id, title, "PWR", id === "battery" ? specs["battery.power"] || raw.source : raw.scope);
      label = key.slice(split + 1);
    } else if (/^(vm|docker|pod)\./.test(key)) {
      const [kind, id, field] = key.split(".");
      const type = subjectTypes[kind], prefix = `${kind}.${id}.`;
      g = group(`${kind}:${id}`, specs[prefix + "name"] || type.name, type.icon, specs[prefix + "state"] || "");
      label = type.fields[field] || field;
    } else {
      g = other(); label = key;
    }
    g.readings.push({...raw, key, label: raw.source?.startsWith("LibreHardwareMonitor ") ? raw.scope : pretty(label)});
  }
  for (const [key, value] of Object.entries(specs)) {
    if (!key.startsWith("storage.") || key.startsWith("storage.root.")) continue;
    const disk = key.slice(8);
    const sectors = value.match(/sectors_512B=(\d+)/);
    if (!sectors) continue;
    const g = group("disk:" + disk, "Storage · " + disk, "SSD", value.split(";")[0].replace("model=", ""));
    g.readings.push({label:"Capacity", value:Number(sectors[1]) * 512, unit:"bytes", source:"Linux block device capacity"});
  }
  if (specs.graphics && !Array.from(result.keys()).some(key => key.startsWith("gpu:"))) {
    group("gpu:inventory", "Graphics", "GPU", specs.graphics, "Windows did not expose a usable GPU counter.");
  }
  for (const i of sample.interfaces || []) {
    const virtual = /^(veth|br-|docker|tailscale|tun|tap|virbr)/.test(i.name);
    const g = virtual ? group("virtual-net", "Virtual interfaces", "NET", "Containers, bridges and tunnels") :
      group("net:" + i.name, "Network · " + i.name, "NET", "Interface traffic");
    for (const [field, label, unit] of [
      ["rx_bytes_s","Receive","B/s"],["tx_bytes_s","Transmit","B/s"],
      ["rx_bytes","Received total","bytes"],["tx_bytes","Sent total","bytes"],
      ["speed_mbps","Link speed","Mbps"],["wifi_signal_dbm","Wi-Fi signal","dBm"],["wifi_link_mbps","Wi-Fi link speed","Mbps"],
    ]) {
      if (i[field] == null && !field.endsWith("_bytes_s")) continue;
      g.readings.push({key:`interface:${i.name}:${field}`, label:virtual ? i.name + " · " + label : label, value:i[field], unit, source:"Host interface counters"});
    }
  }
  const order = (g) => ({cpu:0,gpu:1,board:2,memory:3,disk:4,storage:5,fans:6,vrm:7,psu:8,nic:9,net:10,vm:13})[g.id.split(":")[0]] ?? 11;
  return Array.from(result.values()).sort((a,b) => order(a)-order(b) || a.title.localeCompare(b.title));
}

function representative(component) {
  const values = component.readings.filter(r => Number.isFinite(r.value));
  const temps = values.filter(r => r.unit === "°C");
  if (temps.length) return temps.find(r => /package id|composite|^gpu hotspot$|^system temperature$/i.test(r.label)) ||
    temps.reduce((a,b) => a.value >= b.value ? a : b);
  return values.find(r => /utilization|power|throughput|fan|resident ram/i.test(r.label)) || values[0];
}

function hostOverview(sample) {
  const readings = sample.readings || {};
  const find = predicate => Object.entries(readings)
    .find(([key, reading]) => Number.isFinite(reading.value) && predicate(key, reading))?.[1];
  const temp = (key, reading, prefix) => key.startsWith(prefix) && reading.unit === "°C";
  const cpuTemp = find((key,r) => temp(key,r,"cpu.") && /package|die/i.test(r.scope))
    || find((key,r) => /^sensor\.(coretemp|k10temp|zenpower)\./.test(key) && /package id|tdie|tctl/i.test(key) && r.unit === "°C")
    || find((key,r) => /^sensor\.(coretemp|k10temp|zenpower)\./.test(key) && r.unit === "°C");
  const gpuTemp = find((key,r) => /^sensor\.(amdgpu|nvidia)\./.test(key) && /junction/i.test(key) && r.unit === "°C")
    || find((key,r) => temp(key,r,"gpu.") || /^sensor\.(amdgpu|nvidia)\./.test(key) && r.unit === "°C");
  const gpuLoad = find((key,r) => /^gpu\..+\.utilization$/.test(key) && r.unit === "%");
  const board = find((key,r) => temp(key,r,"board.") || /sensor\.(nct\w+|it87\w*)\./.test(key) && /SYSTIN/i.test(key) && r.unit === "°C");
  const disk = ["Storage", readings["storage.root.utilization"], "System drive used"];
  const net = (sample.interfaces || []).find(i => Number.isFinite(i.rx_bytes_s) && !/^lo(?:opback)?/i.test(i.name));
  const alternate = readings["supply.battery.capacity"] ?
    ["Battery", readings["supply.battery.capacity"], sample.specs?.["battery.power"] || "Charge remaining"] :
    net ? ["Network", {value:net.rx_bytes_s, unit:"B/s"}, "Receive · " + net.name] :
    ["CPU clock", readings["cpu.clock"], "Processor frequency"];
  return [
    ["Processor", cpuTemp || readings["cpu.utilization"], cpuTemp ? "CPU temperature" : "CPU utilization"],
    gpuTemp || gpuLoad ? ["Graphics", gpuTemp || gpuLoad, gpuTemp ? "GPU temperature" : "GPU utilization"] : disk,
    board ? ["Motherboard", board, "System sensor"] : gpuTemp || gpuLoad ? disk : alternate,
    ["Memory", readings["memory.utilization"], "System RAM used"],
  ];
}

function overview(sample, subject) {
  const items = subject ? subjectTypes[subject.kind].overview.map(([label, field, note]) =>
    [label, sample.readings?.[subject.prefix + field], note]) : hostOverview(sample);
  const strip = $("metrics");
  if (!strip.childElementCount) {
    strip.replaceChildren(...items.map(() => $("metric-template").content.cloneNode(true)));
  }
  items.forEach(([label, reading, note], i) => {
    const node = strip.children[i];
    const output = node.querySelector(".metric-value");
    const next = format(reading?.value, reading?.unit);
    node.querySelector(".metric-label").textContent = label;
    node.querySelector(".metric-note").textContent = note;
    if (output.textContent !== next) {
      output.textContent = next;
      output.classList.remove("changed");
      if (!reducedMotion.matches) {
        // Restart the animation only when the displayed reading changes.
        void output.offsetWidth;
        output.classList.add("changed");
      }
    }
  });
}

function componentDetail(component, focus) {
  selected = component.id;
  $("detail").hidden = false;
  $("detail-title").textContent = component.title;
  $("detail-description").textContent = component.description || component.note;
  if (!focus && $("readings").contains(document.activeElement)) return;
  const ordered = component.readings.toSorted((a, b) => {
    const priority = r => r.unit === "°C" ? (/package id|hotspot|system temperature/i.test(r.label) ? 0 : 1) : 2;
    return priority(a) - priority(b);
  });
  const rows = ordered.map(r => {
    const row = document.createElement("div"); row.className = "reading-row";
    const left = document.createElement("div");
    const label = document.createElement(r.key && labels.has(r.key) ? "button" : "span");
    label.textContent = r.label;
    if (label.tagName === "BUTTON") {
      label.className = "reading-button";
      label.addEventListener("click", () => {
        metricMenu.value = r.key;
        animateChart("reveal");
        $("chart").scrollIntoView({block:"nearest"});
      });
    }
    const source = document.createElement("small"); source.className = "reading-source";
    source.textContent = r.value == null ? (r.reason || "Unavailable") : (r.scope || r.source || "");
    if (r.source) source.title = r.source;
    left.append(label, source);
    const right = document.createElement("span"); right.className = "reading-number";
    right.textContent = format(r.value, r.unit);
    row.append(left, right);
    return row;
  });
  if (!rows.length) {
    const note = document.createElement("p"); note.className = "muted"; note.textContent = component.note; rows.push(note);
  }
  $("readings").replaceChildren(...rows);
  for (const button of document.querySelectorAll(".component")) button.setAttribute("aria-pressed", String(button.dataset.component === selected));
  if (focus) {
    const current = representative(component);
    if (current?.key && labels.has(current.key) && current.key !== metricMenu.value) {
      metricMenu.value = current.key;
      animateChart("reveal");
    }
    const inspector = $("detail");
    inspector.classList.remove("enter");
    void inspector.offsetWidth;
    inspector.classList.add("enter");
    if (matchMedia("(max-width: 780px)").matches) {
      inspector.focus({preventScroll:true});
      inspector.scrollIntoView({block:"nearest"});
    }
  }
}

const option = (value, label) => new Option(label, value);
function readingAt(sample, key) {
  if (key.startsWith("interface:")) {
    const [, iface, field] = key.split(":");
    return sample.interfaces?.find(x => x.name === iface)?.[field] ?? null;
  }
  return sample.readings?.[key]?.value ?? null;
}
function draw() {
  cancelAnimationFrame(animationFrame);
  paintChart();
}

function animateChart(mode) {
  cancelAnimationFrame(animationFrame);
  if (reducedMotion.matches) { paintChart(); return; }
  let start;
  function frame(now) {
    start ??= now;
    const phase = Math.min(1, (now-start)/320);
    const eased = 1 - (1-phase)**3;
    paintChart(mode === "reveal" ? eased : 1, mode === "pulse" ? phase : 1);
    if (phase < 1) animationFrame = requestAnimationFrame(frame);
  }
  animationFrame = requestAnimationFrame(frame);
}

function paintChart(reveal = 1, pulse = 1) {
  const width = chart.clientWidth, height = chart.clientHeight;
  if (!width || !height) return;
  const ratio = window.devicePixelRatio || 1;
  chart.width = Math.round(width * ratio); chart.height = Math.round(height * ratio);
  const ctx = chart.getContext("2d"); ctx.scale(ratio, ratio);
  const css = getComputedStyle(document.documentElement);
  const muted = css.getPropertyValue("--muted").trim();
  const rule = css.getPropertyValue("--rule").trim();
  const accent = css.getPropertyValue("--accent").trim();
  const key = metricMenu.value;
  const descriptor = labels.get(key);
  const data = history.map(point => readingAt(point, key));
  const measured = data.filter(Number.isFinite);
  if (!measured.length) {
    $("chart-status").textContent = "No history for this reading yet";
    ctx.fillStyle = muted; ctx.font = "13px system-ui";
    ctx.fillText("Waiting for samples", 12, 28);
    return;
  }
  $("chart-status").textContent = `${measured.length} samples · ${descriptor?.label || "Reading"}`;
  const min = Math.min(...measured), max = Math.max(...measured);
  const low = descriptor?.unit === "%" ? 0 : min - Math.max((max-min)*.1, .5);
  const high = descriptor?.unit === "%" ? Math.max(100,max) : max + Math.max((max-min)*.1,.5);
  const left = 69, top = 10, bottom = height - 23, right = width - 10;
  for (let i=0; i<4; i++) {
    const y = top + (bottom-top)*i/3;
    ctx.strokeStyle=rule;ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(right,y);ctx.stroke();
    ctx.fillStyle=muted;ctx.font="11px monospace";
    ctx.fillText(format(high-(high-low)*i/3,descriptor?.unit || ""),1,y+5,left-4);
  }
  function timeLabel(value) {
    const date = new Date(value);
    return Number.isFinite(date.valueOf()) ? date.toLocaleTimeString([], {hour:"2-digit",minute:"2-digit"}) : "";
  }
  const captures = history.map(point => Date.parse(point.captured_at));
  const first = captures[0], last = captures.at(-1);
  ctx.fillText(timeLabel(history[0]?.captured_at),left,bottom+17);
  ctx.textAlign="right";ctx.fillText(timeLabel(history.at(-1)?.captured_at),right,bottom+17);
  ctx.save();
  ctx.beginPath(); ctx.rect(left-4,top-8,(right-left+12)*reveal,bottom-top+16); ctx.clip();
  ctx.strokeStyle=accent;ctx.fillStyle=accent;ctx.lineWidth=2;
  let previous=null;
  let endpoint=null;
  data.forEach((v,i) => {
    if (!Number.isFinite(v)) { previous=null; return; }
    const fraction = last > first && Number.isFinite(captures[i]) ? (captures[i]-first)/(last-first) : i/Math.max(1,data.length-1);
    const point = [left+(right-left)*fraction,bottom-(bottom-top)*(v-low)/(high-low)];
    if (previous) {
      ctx.beginPath();ctx.moveTo(...previous);ctx.lineTo(...point);ctx.stroke();
    } else {
      ctx.beginPath();ctx.arc(...point,2.4,0,Math.PI*2);ctx.fill();
    }
    previous=point;
    endpoint=point;
  });
  if (endpoint) {
    if (pulse < 1) {
      ctx.globalAlpha = (1-pulse)*.28;
      ctx.beginPath();ctx.arc(...endpoint,4+6*pulse,0,Math.PI*2);ctx.fill();
      ctx.globalAlpha=1;
    }
    ctx.beginPath();ctx.arc(...endpoint,3.3,0,Math.PI*2);ctx.fill();
  }
  ctx.restore();
}

function render(device, subject, selectFirst = false) {
  latest = device;
  const sample = device?.latest || {};
  const hostSpecs = sample.specs || {};
  $("host-title").textContent = subject ? subject.name : device.name;
  const notices = Object.entries(hostSpecs).filter(([key]) => key.startsWith("monitor.")).map(([, message]) => message);
  const description = subject ?
    [device.name, subject.state, subject.description] :
    [hostSpecs.cpu, hostSpecs.motherboard, ...notices];
  $("host-description").textContent = description.filter(Boolean).join("  ·  ") || "Waiting for hardware readings";
  overview(sample, subject);
  const components = groups(sample).filter(group => subject ?
    group.id === subject.key : !/^(vm|docker|pod):/.test(group.id));
  if (selectFirst && components.length) selected = components[0].id;
  labels = new Map(components.flatMap(g => g.readings.filter(r => r.key && (subject || r.value != null)).map(r =>
    [r.key, {...r, label: subject ? r.label : g.title + " · " + r.label}])));
  const oldMetric = metricMenu.value;
  const options = Array.from(labels, ([key, r]) => option(key, r.label));
  if (JSON.stringify(options.map(o => [o.value,o.text])) !== JSON.stringify(Array.from(metricMenu.options,o => [o.value,o.text]))) {
    metricMenu.replaceChildren(...options);
    const firstTemp = Array.from(labels).find(([key,r]) => r.unit === "°C" && /package id|tctl|tdie/i.test(key))?.[0]
      || Array.from(labels).find(([,r]) => r.unit === "°C")?.[0];
    metricMenu.value = labels.has(oldMetric) ? oldMetric :
      (subject && labels.has(subject.prefix + "cpu") ? subject.prefix + "cpu" : firstTemp || labels.keys().next().value || "");
  }
  const auxiliary = g => /^(thermal|supply:|chip:|other|virtual-net)/.test(g.id);
  const focusedComponent = document.activeElement?.dataset?.component;
  function componentButton(g) {
    const button = $("component-template").content.firstElementChild.cloneNode(true);
    const measured = g.readings.filter(r => Number.isFinite(r.value)).length, key = representative(g);
    button.dataset.component = g.id;
    button.setAttribute("aria-pressed",String(g.id === selected));
    button.querySelector(".component-title").textContent = g.title;
    button.querySelector(".component-description").textContent = g.description || g.note;
    button.querySelector(".component-status").textContent = measured ? `${measured} ${measured === 1 ? "reading" : "readings"}` : "Unavailable";
    const value = button.querySelector(".component-reading");
    value.textContent = key ? format(key.value,key.unit) : "No telemetry";
    if (!key) value.classList.add("muted");
    button.addEventListener("click", () => componentDetail(g, true));
    return button;
  }
  $("components").replaceChildren(...components.filter(g => !auxiliary(g)).map(componentButton));
  const extras = components.filter(auxiliary);
  $("auxiliary").hidden = !extras.length;
  $("aux-components").replaceChildren(...extras.map(componentButton));
  if (focusedComponent) {
    Array.from(document.querySelectorAll(".component"))
      .find(button => button.dataset.component === focusedComponent)?.focus({preventScroll:true});
  }
  const open = components.find(g => g.id === selected);
  if (open) componentDetail(open, false);
  else $("detail").hidden = true;
  $("coverage").textContent = `${components.length} components · ${components.filter(representative).length} reporting`;
  const stamp = new Date(sample.captured_at);
  $("timestamp").textContent = Number.isFinite(stamp.valueOf()) ? "Sample " + stamp.toLocaleString() : "Waiting for telemetry";
}

async function get(path) {
  const response = await fetch(path, {headers:{"X-HomeMon-Dashboard":"1"}, cache:"no-store"});
  if (!response.ok) throw Error(response.status);
  return response.json();
}
function deviceSubjects(device) {
  const specs = device?.latest?.specs || {};
  return Object.entries(specs).flatMap(([key, name]) => {
    const match = key.match(/^(vm|docker|pod)\.([^.]+)\.name$/);
    if (!match) return [];
    const [, kind, id] = match, prefix = `${kind}.${id}.`;
    return [{
      kind, id, name, prefix, key: `${kind}:${id}`,
      state: specs[prefix + "state"] || "Unknown",
      description: specs[prefix + "description"] || specs[prefix + "os"] || "",
    }];
  }).sort((a, b) => a.name.localeCompare(b.name));
}

function hrefFor(device, subject = "") {
  const route = new URLSearchParams({device});
  if (subject) {
    const [kind, id] = subject.split(":");
    if (Object.hasOwn(subjectTypes, kind) && id) route.set(kind, id);
  }
  return "#" + route.toString();
}

function syncOptions(menu, next, chosen) {
  if (JSON.stringify(Array.from(menu.options, o => [o.value,o.text])) !== JSON.stringify(next)) {
    menu.replaceChildren(...next.map(([value, label]) => option(value, label)));
  }
  menu.value = chosen;
}

function inventoryLink(kind, url, name, description, state) {
  const link = document.createElement("a");
  link.className = kind;
  link.href = url;
  const label = document.createElement("span");
  label.className = "picker-label";
  const title = document.createElement("strong");
  title.textContent = name;
  label.append(title);
  if (description) {
    const note = document.createElement("small");
    note.className = "muted";
    note.textContent = description;
    label.append(note);
  }
  const status = document.createElement("span");
  status.className = /^(online|running)$/i.test(state) ? "picker-state online" : "picker-state";
  status.textContent = state;
  link.append(label, status);
  return link;
}

function renderInventory() {
  const list = $("device-list");
  const info = inventory.map(device => [device.id, device.name, device.latest?.specs?.cpu, !!device.revoked, !!device.stale, deviceSubjects(device)]);
  const signature = JSON.stringify(info);
  if (list.dataset.signature !== signature) {
    const focused = list.contains(document.activeElement) ? document.activeElement.href : "";
    list.replaceChildren(...info.map(([id, name, cpu, revoked, stale, subjects]) => {
      const row = document.createElement("article");
      row.className = "picker-host";
      row.append(inventoryLink("device-link", hrefFor(id), name, cpu, revoked ? "Revoked" : stale ? "Stale" : "Online"));
      for (const [kind, type] of Object.entries(subjectTypes)) {
        const matching = subjects.filter(subject => subject.kind === kind);
        if (!matching.length) continue;
        const sub = document.createElement("div");
        sub.className = "picker-subjects";
        sub.setAttribute("aria-label", type.plural);
        sub.append(...matching.map(subject => inventoryLink("subject-link", hrefFor(id, subject.key),
          subject.name, subject.kind === "vm" ? "" : `${type.name} · ${subject.description}`, subject.state)));
        row.append(sub);
      }
      return row;
    }));
    list.dataset.signature = signature;
    if (focused) Array.from(list.querySelectorAll("a")).find(link => link.href === focused)?.focus();
  }
  const counts = [`${inventory.length} ${inventory.length === 1 ? "device" : "devices"}`];
  const subjects = info.flatMap(item => item[5]);
  for (const [kind, type] of Object.entries(subjectTypes)) {
    const count = subjects.filter(subject => subject.kind === kind).length;
    const label = count === 1 ? type.name : type.plural;
    if (count) counts.push(`${count} ${kind === "vm" ? label.toLowerCase() : label}`);
  }
  $("picker-status").textContent = inventory.length ? counts.join(" · ") : "No enrolled devices";
}

function enter(screen, title) {
  for (const id of ["picker", "dashboard"]) $(id).hidden = id !== screen;
  const panel = $(screen);
  panel.classList.remove("arrive");
  if (!reducedMotion.matches) {
    void panel.offsetWidth;
    panel.classList.add("arrive");
  }
  $(title).focus({preventScroll:true});
  window.scrollTo(0, 0);
}

async function fetchHistory(deviceId) {
  if (historyPending === deviceId) return;
  historyPending = deviceId;
  const request = ++historyRequest;
  try {
    const points = await get(`/data/devices/${encodeURIComponent(deviceId)}/history`);
    if (request !== historyRequest || latest?.id !== deviceId) return;
    const hadHistory = history.length > 0;
    const newSample = points.at(-1)?.captured_at !== history.at(-1)?.captured_at;
    history = points;
    historyDevice = deviceId;
    if (!hadHistory) animateChart("reveal");
    else if (newSample) animateChart("pulse");
    else draw();
  } catch {
    if (request === historyRequest) {
      $("chart-status").textContent = "History temporarily unavailable";
    }
  } finally {
    if (request === historyRequest) historyPending = "";
  }
}

function syncRoute() {
  const route = new URLSearchParams(location.hash.slice(1));
  const requested = route.get("device");
  const device = inventory.find(d => d.id === requested);
  if (!device) {
    renderInventory();
    if (requested) $("picker-status").textContent = "That device is unavailable. Choose a device.";
    if (routeKey !== "picker") enter("picker", "picker-title");
    routeKey = "picker";
    latest = null;
    history = [];
    historyDevice = "";
    historyPending = "";
    historyRequest++;
    return;
  }
  const subjects = deviceSubjects(device);
  const subject = subjects.find(item => item.id === route.get(item.kind));
  const subjectKey = subject?.key || "";
  const key = device.id + "/" + subjectKey;
  const changed = key !== routeKey;
  if (changed) {
    selected = "";
    metricMenu.value = "";
  }
  routeKey = key;
  routeSubject = subjectKey;
  if (historyDevice !== device.id) history = [];
  syncOptions(deviceMenu, inventory.map(d => [d.id,d.name]), device.id);
  syncOptions(subjectMenu, [["", "Host"], ...subjects.map(item =>
    [item.key, item.kind === "vm" ? item.name : `${subjectTypes[item.kind].name} · ${item.name}`])], subjectKey);
  subjectMenu.disabled = subjects.length === 0;
  subjectMenu.title = subjects.length === 0 ? "For Docker containers, open Workloads on the device running Docker." : "";
  render(device, subject, changed);
  if (changed) {
    enter("dashboard", "host-title");
    if (history.length) animateChart("reveal");
    else draw();
  }
  fetchHistory(device.id);
}

async function refresh() {
  if (busy) return;
  busy = true;
  try {
    inventory = await get("/data/devices");
    syncRoute();
    const connection = $("connection");
    connection.textContent = latest?.revoked ? "Revoked" : latest?.stale ? "Device stale" : "Connected";
    const style = "badge " + (latest?.stale || latest?.revoked ? "warn" : "live");
    if (connection.className !== style) connection.className = style;
  } catch {
    $("connection").textContent = "Connection unavailable";
    $("connection").className = "badge warn";
    if (!latest) $("picker-status").textContent = "HomeMon API unavailable. Check the local service.";
  } finally {busy = false;}
}
window.addEventListener("hashchange", syncRoute);
deviceMenu.addEventListener("change", () => { location.hash = hrefFor(deviceMenu.value); });
subjectMenu.addEventListener("change", () => {
  if (subjectMenu.value !== routeSubject) location.hash = hrefFor(deviceMenu.value, subjectMenu.value);
});
metricMenu.addEventListener("change", () => animateChart("reveal"));
$("close-detail").addEventListener("click", () => {
  const active = Array.from(document.querySelectorAll(".component")).find(button => button.dataset.component === selected);
  selected = ""; $("detail").hidden = true;
  if (active) {active.setAttribute("aria-pressed","false"); active.focus();}
});
new ResizeObserver(draw).observe(chart);
refresh();
setInterval(refresh,5000);
