/** @fileoverview require-fetch-timeout — the documentation and executable examples of `@sarj/require-fetch-timeout`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_FETCH_TIMEOUT_DOCUMENTATION = {
  summary:
    "Require an explicit abort signal on analyzable native fetch calls and configured fetch clients.",
  rationale:
    "An unbounded request can occupy work indefinitely when an upstream stalls, before the headers or in the middle of the body.",
  remediation:
    "Pass an abort signal, such as `AbortSignal.timeout(ms)`, in the fetch init. It also covers the body, unlike an abort timer that is cleared before the body is read.",
  category: "correctness",
  limitations: [
    "Signal presence establishes an explicit cancellation path, not a guaranteed timeout. Literal null, global undefined, and void 0 do not provide a signal. Erased TypeScript wrappers preserve the same analysis. Unknown spreads and dynamic values are not inferred. Forwarded Request objects retain their signal unless an init explicitly resets it to null.",
    "Unshadowed native fetch members and bounded stable const aliases or destructuring are recognized. Reassigned, defaulted and unknown aliases and arbitrary forwarding functions are excluded.",
    'To check a fetch-compatible client that relies on its caller for cancellation, set `fetchImports: [{ "module": "./http-client", "export": "request" }]`. Use the exact import specifier as written in source and `"default"` for a default export. Direct calls through imported names, import aliases and namespace members are checked like native fetch: an init without a signal is reported whatever the URL is, and a lone argument only when it counts as a URL. Configure only clients that take `(input, init)` and forward the caller’s signal.',
    "Visible writes, callable escapes, whole-global escapes and mutation capabilities anywhere in the file invalidate native fetch identity, including earlier captures. Known unrelated global member writes and typeof global checks do not. Static constructor members and destructuring projections invalidate the proof; indirect reflection and external monkeypatches are not inferred.",
    "A lone argument counts as a URL when it is a string, a template, a concatenation, `new URL()`, `String()`, `.toString()`, `.href`, a call of a function in this file declared to return `string`, a const bound to one of these, a variable annotated `string`, `URL` or both, or a call such as `withBase(\"/items\")`, whose name contains the word base, endpoint, href, path, uri or url and whose only argument is a literal path. A function declaration or const function in this file has to be declared to return `string`, whatever its name. Any other lone argument may be a Request and is not reported.",
    "For native fetch, an init parameter is followed only through a non-exported function that is always called directly, fetches a URL as above or the result of any helper with such a name, and only reads the init. One caller whose init is unknown keeps it silent, and so do a default value, a read of `init.signal` and more than three functions in a row.",
    "For native fetch, a cleared deadline is reported only for a const `AbortController` whose single abort is in the callback of a `setTimeout` stored in a variable, cleared by a statement that always runs before the body is read, in the `finally` of a returned response, or in `.finally()` on the fetch. Every use of the response has to be a return, a body read such as `.json()`, or one of `headers`, `ok`, `redirected`, `status`, `statusText` and `url`. Passing it on, reading or destructuring `.body`, passing the promise of a body read to a function or into a list, or replacing it keeps the rule silent, and so does a spread after the signal, or `stream` or `upgrade` anywhere in the function, because bounding only the wait for the headers is right for a stream.",
    "Accessors and unproved prototypes are excluded because native option conversion can attach or replace a signal before it is read.",
  ],
  examples: [
    {
      id: "bounded-fetch",
      title: "Bound the request",
      outcome: "no-match",
      files: [
        {
          path: "src/client.ts",
          source: "await fetch(url, { signal: AbortSignal.timeout(5000) });",
        },
      ],
      focusPath: "src/client.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unbounded-fetch",
      title: "Do not leave fetch unbounded",
      outcome: "match",
      files: [
        {
          path: "src/client.ts",
          source: "await fetch('https://api.example.com/items');",
        },
      ],
      focusPath: "src/client.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "unbounded-built-url",
      title: "Bound a request whose URL comes from a helper",
      outcome: "match",
      files: [
        {
          path: "src/client.ts",
          source: 'await fetch(withBase("/api/items"));',
        },
      ],
      focusPath: "src/client.ts",
      expectedCount: 1,
    },
    {
      id: "deadline-without-body",
      scenarioId: "cleared-deadline",
      title: "Keep the deadline until the body is read",
      outcome: "match",
      files: [
        {
          path: "src/client.ts",
          source: `const controller = new AbortController();
const timer = setTimeout(() => controller.abort(), 5000);
const response = await fetch(url, { signal: controller.signal });
clearTimeout(timer);
const items = await response.json();`,
        },
      ],
      focusPath: "src/client.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "deadline-with-body",
      scenarioId: "cleared-deadline",
      title: "Cover the body with the deadline",
      outcome: "no-match",
      files: [
        {
          path: "src/client.ts",
          source: `const response = await fetch(url, { signal: AbortSignal.timeout(5000) });
const items = await response.json();`,
        },
      ],
      focusPath: "src/client.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
