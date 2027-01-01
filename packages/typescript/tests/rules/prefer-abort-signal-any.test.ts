import rule from "../../src/rules/prefer-abort-signal-any.js";
import { ruleTester } from "./_tester.js";

const MAKE = "const other = new AbortController();";
const FORWARD = 'signal.addEventListener("abort", () => other.abort());';
const forwarded = (signal: string) => [{ messageId: "forwarded", data: { controller: "other", signal } }];

ruleTester({ lang: "ts" }).run("prefer-abort-signal-any", rule, {
  valid: [
    { name: "combined signals", code: `function run(signal: AbortSignal) { ${MAKE} return AbortSignal.any([other.signal, signal]); }` },
    { name: "throws first", code: `function run(signal: AbortSignal) { signal.throwIfAborted(); ${MAKE} ${FORWARD} }` },
    { name: "checks after adding the listener", code: `function run(signal: AbortSignal) { ${MAKE} ${FORWARD} if (signal.aborted) other.abort(); }` },
    { name: "checks through a destructured property", code: `function run(signal: AbortSignal) { const { aborted } = signal; if (aborted) return; ${MAKE} ${FORWARD} }` },
    { name: "does more than forward", code: `function run(signal: AbortSignal) { ${MAKE} signal.addEventListener("abort", () => { other.abort(); log(); }); }` },
    { name: "does something else", code: 'function run(signal: AbortSignal) { signal.addEventListener("abort", () => stop()); }' },
    { name: "a named listener", code: 'function run(signal: AbortSignal) { signal.addEventListener("abort", stop); }' },
    { name: "an upload", code: 'function run(signal: AbortSignal) { const other = new XMLHttpRequest(); signal.addEventListener("abort", () => other.abort()); }' },
    { name: "an unknown target", code: `function run(signal: AbortSignal, other: Writer) { ${FORWARD} }` },
    { name: "a shadowed AbortController", code: `import { AbortController } from "./writer"; function run(signal: AbortSignal) { ${MAKE} ${FORWARD} }` },
    { name: "its own deadline", code: `function run(ms: number) { const signal = AbortSignal.timeout(ms); ${MAKE} ${FORWARD} }` },
    { name: "a signal from a call on a parameter", code: `function run(source: Source) { const signal = source.open(); ${MAKE} ${FORWARD} }` },
    { name: "a module signal", code: `declare const signal: AbortSignal; ${MAKE} ${FORWARD}` },
    { name: "another event", code: `function run(signal: Light) { ${MAKE} signal.addEventListener("change", () => other.abort()); }` },
    { name: "a database transaction", code: `function run(transaction: IDBTransaction) { ${MAKE} transaction.addEventListener("abort", () => other.abort()); }` },
    { name: "a test", filename: "src/run.test.ts", code: `function run(signal: AbortSignal) { ${MAKE} ${FORWARD} }` },
  ],
  invalid: [
    { name: "a parameter", code: `function run(signal: AbortSignal) { ${MAKE} ${FORWARD} }`, errors: forwarded("signal") },
    { name: "a destructured parameter", code: `const run = ({ signal }: Options) => { ${MAKE} ${FORWARD} };`, errors: forwarded("signal") },
    { name: "a signal read from the parameter", code: `function run(options: Options) { const { signal } = options; ${MAKE} ${FORWARD} }`, errors: forwarded("signal") },
    { name: "the signal of a request", code: `async function POST(request: Request) { await request.json(); ${MAKE} request.signal.addEventListener("abort", () => { other.abort(request.signal.reason); }, { once: true }); }`, errors: forwarded("request.signal") },
    { name: "an optional signal", code: `function run(signal?: AbortSignal) { ${MAKE} signal?.addEventListener("abort", () => other.abort()); }`, errors: forwarded("signal") },
    { name: "an optional parent over two lines", code: `function run(options?: Options) { ${MAKE} options\n  ?.signal.addEventListener("abort", () => other.abort()); }`, errors: forwarded("options?.signal") },
    { name: "a cast", code: `function run(options: unknown) { ${MAKE} (options as Options).signal.addEventListener("abort", () => other.abort()); }`, errors: forwarded("(options as Options).signal") },
    { name: "a check in another function", code: `function run(signal: AbortSignal) { ${MAKE} ${FORWARD} } function wait(signal: AbortSignal) { signal.throwIfAborted(); }`, errors: forwarded("signal") },
  ],
});
