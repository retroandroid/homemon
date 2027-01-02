import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {createContext, runInContext} from "node:vm";

const element = () => ({addEventListener() {}, setAttribute() {}});
const context = createContext({
  document: {getElementById: element, documentElement: {dataset: {}}},
  window: {addEventListener() {}},
  localStorage: {getItem: () => null},
  matchMedia: () => ({matches: false, addEventListener() {}}),
  ResizeObserver: class {observe() {}},
  fetch: () => new Promise(() => {}),
  setInterval() {},
  URLSearchParams,
});
const path = new URL("../src/homemon/web/static/dashboard.js", import.meta.url);
runInContext(readFileSync(path, "utf8"), context);
const result = runInContext(`
  const sample = {
    specs: {"vm.v.name":"Guest", "docker.c.name":"Web", "pod.p.name":"Cache"},
    readings: {
      "vm.v.cpu": {value: 5, unit: "%"},
      "docker.c.read_total": {value: 1024, unit: "bytes"},
      "pod.p.cpu": {value: 27, unit: "mCPU"},
    },
  };
  const subjects = deviceSubjects({latest: sample});
  JSON.stringify({
    routes: subjects.map(item => hrefFor("host", item.key)),
    labels: groups(sample).filter(item => /^(vm|docker|pod):/.test(item.id))
      .map(item => [item.id, item.readings[0].label]).sort(),
    cpu: format(20, "%"),
    windowsOverview: hostOverview({readings: {
      "cpu.utilization": {value: 18, unit: "%"},
      "storage.root.utilization": {value: 62, unit: "%"},
      "supply.battery.capacity": {value: 78, unit: "%"},
      "memory.utilization": {value: 43, unit: "%"},
    }}).map(([name, reading]) => [name, reading?.value]),
  });
`, context);
assert.deepEqual(JSON.parse(result), {
  routes: ["#device=host&pod=p", "#device=host&vm=v", "#device=host&docker=c"],
  labels: [["docker:c", "Block reads total"], ["pod:p", "CPU"], ["vm:v", "CPU"]],
  cpu: "20%",
  windowsOverview: [["Processor", 18], ["Storage", 62], ["Battery", 78], ["Memory", 43]],
});
