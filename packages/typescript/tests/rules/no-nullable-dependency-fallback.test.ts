import rule from "../../src/rules/no-nullable-dependency-fallback.js";
import { ruleTester } from "./_tester.js";

const ERROR = { messageId: "fallback" } as const;

ruleTester().run("no-nullable-dependency-fallback", rule, {
  valid: [
    "function get(options: { fetch: typeof globalThis.fetch }) { return options.fetch('/items'); }",
    "function notify(sender?: Sender) { sender?.send(); }",
    "function title(options: { label?: string }) { return options.label ?? 'Untitled'; }",
    "function time(options: { now?: Date }) { const now = options.now ?? new Date(); return now.getTime(); }",
    "class Service { constructor(load?: () => void) { const actual = load ?? defaultLoad; actual(); } }",
    "function run(options: { fetch?: typeof globalThis.fetch }, globalThis: Host) { return (options.fetch ?? globalThis.fetch)('/items'); }",
    { filename: "service.test.ts", code: "function get(options: { fetch?: typeof globalThis.fetch }) { const request = options.fetch ?? globalThis.fetch; return request('/items'); }" },
  ],
  invalid: [
    { code: "function get(options: { fetch?: typeof globalThis.fetch }) { const request = options.fetch ?? globalThis.fetch; return request('/items'); }", errors: [ERROR] },
    { code: "function run(factory: Factory | null) { return (factory ?? defaultFactory)(); }", errors: [ERROR] },
    { code: "interface Options { sleep?: Sleeper } function run(options: Options) { const delay = options.sleep ?? defaultSleep; return delay(20); }", errors: [ERROR] },
    { code: "import { ApiClient } from './api.js'; function run(client?: ApiClient) { const resolved = client ?? new ApiClient(); return resolved.load(); }", errors: [ERROR] },
  ],
});
