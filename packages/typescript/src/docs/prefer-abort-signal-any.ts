/** @fileoverview prefer-abort-signal-any — the documentation and executable examples of `@sarj/prefer-abort-signal-any`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_ABORT_SIGNAL_ANY_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Combine abort signals with `AbortSignal.any` instead of forwarding the event.",
  rationale:
    "The `abort` event happens once. When a request is closed while its body or session is being read, a listener that is added afterwards never runs, and the work that it should stop gets no abort from it. A combined signal is already aborted in that case.",
  remediation:
    "Pass `AbortSignal.any([controller.signal, signal])` to the work and remove the listener. Leave out a signal that is `undefined`, because `AbortSignal.any` throws on it: `[controller.signal, ...(signal ? [signal] : [])]`. The combined signal does not abort `controller`, so code that reads `controller.signal.aborted` or listens to `controller.signal` must use the combined signal.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Reports a listener for `abort` that only calls `controller.abort(...)`, where `controller` is a local `const` made with `new AbortController()`. The signal must be a name or property that ends in `signal` and comes from a parameter, such as `signal`, `options.signal` or `request.signal`.",
    "Any use of `aborted` or `throwIfAborted` in the function that has the parameter silences the rule, also for another signal.",
    "Whether the signal can be aborted by then is not seen. A function that is always called with a fresh signal is reported too.",
    "A controller that is itself returned or passed on, as in `query({ abortController })`, is reported too, but a combined signal cannot replace it. Check `signal.aborted` there and abort the controller.",
    "A listener that does more than abort the controller, and other waits that only listen, are not reported.",
    "Tests and generated files are excluded.",
  ],
  references: [
    "https://developer.mozilla.org/en-US/docs/Web/API/AbortSignal/any_static",
    "https://dom.spec.whatwg.org/#dom-abortsignal-any",
  ],
  examples: [
    {
      id: "forwarded-by-hand",
      title: "An abort while the body is read is missed",
      outcome: "match",
      files: [{
        path: "src/answer.ts",
        source: 'export async function answer(request: Request) {\n  const body = await request.text();\n  const stop = new AbortController();\n  request.signal.addEventListener("abort", () => stop.abort(), { once: true });\n  return fetch("https://model.example.com", { method: "POST", body, signal: stop.signal });\n}\n',
      }],
      focusPath: "src/answer.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "combined-signals",
      title: "Combine the signals",
      outcome: "no-match",
      files: [{
        path: "src/answer.ts",
        source: 'export async function answer(request: Request) {\n  const body = await request.text();\n  const stop = new AbortController();\n  const signal = AbortSignal.any([stop.signal, request.signal]);\n  return fetch("https://model.example.com", { method: "POST", body, signal });\n}\n',
      }],
      focusPath: "src/answer.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
