import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const source = readFileSync(new URL("../background/service-worker.js", import.meta.url), "utf8");
const production = {
  appUrl: "https://ai-powered-meeting-to-action-conver.vercel.app",
  apiUrl: "https://ai-powered-meeting-to-action-converter-9k2z.onrender.com",
};
const local = { appUrl: "http://localhost:3000", apiUrl: "http://localhost:8000" };

function loadWorker(settings) {
  const event = { addListener() {} };
  return vm.createContext({
    URL,
    production,
    local,
    importScripts() {},
    ActionPulseMeeting: { identify() {}, platformAt() {} },
    chrome: {
      storage: {
        local: {
          setAccessLevel() {},
          async get() { return { settings }; },
          async set(values) { settings = values.settings; },
        },
      },
      runtime: {
        onInstalled: event,
        onStartup: event,
        onMessage: event,
        getURL: (path) => `chrome-extension://test/${path}`,
      },
      alarms: { onAlarm: event },
      tabs: { onRemoved: event, onUpdated: event },
      notifications: { onClicked: event, onButtonClicked: event },
    },
  });
}

test("credentials stay within a recognized production or local origin pair", () => {
  const context = loadWorker({});
  vm.runInContext(source, context);
  assert.equal(vm.runInContext("parseConnection(production).apiUrl", context), production.apiUrl);
  assert.equal(vm.runInContext("parseConnection(local).apiUrl", context), local.apiUrl);
  assert.equal(vm.runInContext("parseConnection({ ...production, apiUrl: local.apiUrl })", context), null);
  assert.equal(vm.runInContext(
    "parseConnection({ ...production, apiUrl: 'https://unrelated.onrender.com' })", context
  ), null);
});

test("changing the trusted connection clears the active credential", async () => {
  const context = loadWorker({
    ...production,
    appUrlPinned: true,
    accessToken: "example-bearer",
    userId: "user-id",
  });
  vm.runInContext(source, context);
  assert.equal((await vm.runInContext("getSettings()", context)).accessToken, "example-bearer");
  await vm.runInContext(
    'handle({type: "UPDATE_SETTINGS", data: local}, {url: chrome.runtime.getURL("popup/popup.html")})',
    context
  );
  const settings = await vm.runInContext("getSettings()", context);
  assert.equal(settings.apiUrl, local.apiUrl);
  assert.equal(settings.accessToken, "");
});
