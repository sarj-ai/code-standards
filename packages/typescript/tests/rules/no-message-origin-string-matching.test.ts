// vitest: shared-module-graph
import rule from "../../src/rules/no-message-origin-string-matching.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-message-origin-string-matching", rule, {
  valid: [
    'window.addEventListener("message", event => { event = businessRecord; event.origin.includes("report"); });',
    'window.addEventListener("message", function (event) { var event = businessRecord; event.origin.includes("report"); });',
    'window.addEventListener("message", function ({ origin }) { var origin = "https://other.example"; origin.startsWith("https://"); });',
    'window.addEventListener("message", (event) => { if (event.origin === "https://trusted.example") accept(event.data); });',
    'window.addEventListener("message", (event) => { if (allowedOrigins.includes(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { const url = new URL(event.origin); if (url.hostname === "trusted.example") accept(event.data); });',
    'window.addEventListener("message", (event) => { const url = new URL(event.origin); if (url.pathname.startsWith("/app/")) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (event.data.startsWith("prefix")) accept(event.data); });',
    'window.addEventListener("click", (event) => event.origin.startsWith("https://trusted.example"));',
    'window.addEventListener("message", handler);',
    'function listen(window) { window.addEventListener("message", (event) => event.origin.startsWith("https://trusted.example")); }',
    'function listen(addEventListener) { addEventListener("message", (event) => event.origin.startsWith("https://trusted.example")); }',
    'function listen(window) { window.onmessage = (event) => event.origin.startsWith("https://trusted.example"); }',
    'function listen() { let onmessage; onmessage = (event) => event.origin.startsWith("https://trusted.example"); }',
    'this.onmessage = (event) => event.origin.startsWith("https://trusted.example");',
    'window.onmessage = { handleEvent(event) { event.origin.startsWith("https://trusted.example"); } };',
    'window.addEventListener("message", { set handleEvent(value) { value.origin.startsWith("https://trusted.example"); } });',
    'window.addEventListener("message", { handleEvent(event) { event.origin.startsWith("https://trusted.example"); }, handleEvent(event) { return event.origin === "https://trusted.example"; } });',
    'const safe = { handleEvent(event: MessageEvent) { return event.origin === "https://trusted.example"; } }; window.addEventListener("message", { handleEvent(event: MessageEvent) { event.origin.startsWith("https://trusted.example"); }, ...safe });',
    'window.addEventListener("message", { handleEvent(event: MessageEvent) { event.origin.startsWith("https://trusted.example"); }, get handleEvent() { return (event: MessageEvent) => event.origin === "https://trusted.example"; } });',
    'window.addEventListener("message", { handleEvent(event: MessageEvent) { event.origin.startsWith("https://trusted.example"); }, [dynamicKey]: safe });',
    'channel.addEventListener("message", (event) => event.origin.startsWith("https://trusted.example"));',
    'const onMessage = (event) => event.origin.startsWith("https://trusted.example"); port.addEventListener("message", onMessage);',
    'port.onmessage = (event) => event.origin.startsWith("https://trusted.example");',
    'this.port.onmessage = (event) => event.origin.startsWith("https://trusted.example");',
    'record.origin.includes("warehouse");',
    'window.addEventListener("message", (event) => { items.map(event => event.origin.includes("warehouse")); });',
    'window.addEventListener("message", (event) => { other.origin.includes("warehouse"); });',
    'const onMessage = (event: MessageEvent) => { if (event.origin !== window.location.origin) return; accept(event.data); }; window.addEventListener("message", onMessage); window.removeEventListener("message", onMessage);',
    'window.addEventListener("message", ({ origin }) => { let copy = origin; copy = "https://other.example"; copy.startsWith("https://"); });',
    'window.addEventListener("message", ({ origin }) => { { const origin = "https://other.example"; origin.startsWith("https://"); } if (origin === "https://trusted.example") accept(); });',
    'window.addEventListener("message", (event) => { if (/^https:\\/\\/trusted\\.example$/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/^https:\\/\\/a\\.example$|^https:\\/\\/b\\.example$/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/(?:^https:\\/\\/a\\.example$|^https:\\/\\/b\\.example$)/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/(^https:\\/\\/a\\.example$)|(^https:\\/\\/b\\.example$)/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/(?<origin>^https:\\/\\/trusted\\.example$)/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/^(?:https:\\/\\/a\\.example$|https:\\/\\/b\\.example$)/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/(?:^https:\\/\\/a\\.example|^https:\\/\\/b\\.example)$/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/^(?:https:\\/\\/a\\.example|https:\\/\\/b\\.example)$/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/^https:\\/\\/[a|b]\\.trusted\\.example$/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/^https:\\/\\/[a[|]\\.trusted\\.example$/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/^https:\\/\\/[[a-z]\\q{a|b}]\\.trusted\\.example$/v.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (new RegExp("^https://[[a-z]\\\\q{a|b}]\\\\.trusted\\\\.example$", "v").test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (new RegExp(/^https:\\/\\/[[a-z]\\q{a|b}]\\.trusted\\.example$/v, undefined).test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (new RegExp("^https://[[a-z]\\\\q{a|b}]\\\\.trusted\\\\.example$", "i" + "v").test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (new RegExp("^https://[[a-z]\\\\q{a|b}]\\\\.trusted\\\\.example$", dynamicFlags).test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (new RegExp("^https://[[a-z]\\\\q{a|b}]\\\\.trusted\\\\.example$", ...flags).test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/(^https:\\/\\/trusted\\.example)(?::\\d+)?$/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (/^https:\\/\\/trusted\\.example(?::\\d+$|$)/.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (new RegExp("^https://trusted\\\\.example$").test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (event.origin.match(/^https:\\/\\/[a-z0-9-]+\\.trusted\\.example$/i)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (event.origin.search("^https://trusted\\\\.example$") === 0) accept(event.data); });',
    'function check(RegExp) { window.addEventListener("message", (event) => { if (new RegExp("trusted").test(event.origin)) accept(event.data); }); }',
    'window.addEventListener("message", (event) => { if (dynamicPattern.test(event.origin)) accept(event.data); });',
    'window.addEventListener("message", (event) => { if (event.origin.match(dynamicPattern)) accept(event.data); });',
    'const onMessage = (first, event) => event.origin.startsWith("https://trusted.example"); window.addEventListener("message", onMessage.bind(null, extra));',
    'const onMessage = (first, event) => first.origin.startsWith("https://trusted.example"); window.addEventListener("message", onMessage.bind(...args));',
    {
      filename: "generated/listener.ts",
      code: 'window.addEventListener("message", (event) => event.origin.startsWith("https://trusted.example"));',
    },
  ],
  invalid: [
    {
      code: 'window.addEventListener("message", (event) => { if (event.origin.startsWith("https://trusted.example")) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'addEventListener("message", (event) => event.origin.includes("trusted.example"));',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'globalThis.addEventListener("message", function (message) { return message.origin.endsWith("trusted.example"); }, { passive: true });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'self["addEventListener"]("message", (event) => event["origin"]["startsWith"]("https://trusted.example"));',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'const TYPE = "message"; window.addEventListener(TYPE, (event) => event.origin.includes("example"));',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'const onMessage = (event: MessageEvent) => { if (event.origin.startsWith("https://trusted.example")) accept(event.data); }; window.addEventListener("message", onMessage); window.addEventListener("message", onMessage);',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", onMessage); function onMessage(event: MessageEvent) { if (event.origin.endsWith("trusted.example")) accept(event.data); }',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'function onMessage(this: Window, event: MessageEvent) { if (event.origin.startsWith("https://trusted.example")) accept(event.data); } window.addEventListener("message", onMessage);',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'const handler = { handleEvent(event: MessageEvent) { if (event.origin.includes("trusted.example")) accept(event.data); } }; window.addEventListener("message", handler);',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'function onMessage(event: MessageEvent) { if (event.origin.startsWith("https://trusted.example")) accept(event.data); } window.addEventListener("message", onMessage.bind(null));',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.onmessage = (event) => { if (event.origin.startsWith("https://trusted.example")) accept(event.data); };',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'self["onmessage"] = function (event) { return event.origin.includes("trusted.example"); };',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'globalThis.window.onmessage = onMessage; function onMessage(event: MessageEvent) { return event.origin.endsWith(".trusted.example"); }',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'onmessage = (event) => event.origin.startsWith("https://trusted.example");',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", ({ origin, data }) => { if (origin.startsWith("https://trusted.example")) accept(data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", ({ origin: sender = "" }) => { if (sender.endsWith("trusted.example")) accept(); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { const msg = event; const { origin = "" } = msg; if (origin.includes("trusted.example")) accept(msg.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { const { ["ori" + "gin"]: sender } = event as MessageEvent; if (sender!.startsWith("https://trusted.example")) accept(); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { const normalized = (event.origin || "").toLowerCase().trim(); if (normalized.startsWith("https://trusted.example")) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (event?.origin?.startsWith("https://trusted.example")) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (event.origin.indexOf("https://trusted.example") === 0) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (event.origin.lastIndexOf("trusted.example") !== -1) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (event.origin.search("trusted.example") !== -1) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (event.origin.match(/trusted\\.example/)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (/^https:\\/\\/trusted\\.example/.test(event.origin)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (/trusted\\.example$/.exec(event.origin)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (/^https:\\/\\/a\\.example|https:\\/\\/b\\.example$/.test(event.origin)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (/(?:^https:\\/\\/trusted\\.example$)?/.test(event.origin)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (/(?!^https:\\/\\/trusted\\.example$)/.test(event.origin)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'const pattern = new window.RegExp("trusted\\\\.example"); window.addEventListener("message", (event) => { if (pattern.test(event.origin)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (RegExp("trusted\\\\.example").test(event.origin)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (RE.test(event.origin)) accept(event.data); }); const RE = /trusted\\.example/;',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'const onMessage = (event: MessageEvent) => { if (event.origin.startsWith(window.location.origin)) accept(event.data); }; window.addEventListener("message", onMessage); window.removeEventListener("message", onMessage);',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", ({ origin }) => origin.startsWith("https://trusted.example"));',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { const origin = event.origin; if (origin.startsWith("https://trusted.example")) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { const origin = event.origin ?? ""; if (origin.startsWith("https://trusted.example")) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (/^https:\\/\\/trusted\\.example\\$/.test(event.origin)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.onmessage ??= (event) => { if (event.origin.startsWith("https://trusted.example")) accept(event.data); };',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { const { origin: raw, origin } = event; if (origin.startsWith("https://trusted.example")) accept(raw); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (/(?:^https:\\/\\/trusted\\.example$){0,1}/.test(event.origin)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { if (/(^https:\\/\\/a\\.example|https:\\/\\/b\\.example)(?::\\d+)?$/.test(event.origin)) accept(event.data); });',
      errors: [{ messageId: "originMatch" }],
    },
    {
      code: 'window.addEventListener("message", (event) => { const { origin } = event; origin.startsWith("a"); event.origin.startsWith("b"); });',
      errors: [
        { messageId: "originMatch", column: 75 },
        { messageId: "originMatch", column: 99 },
      ],
    },
  ],
});
