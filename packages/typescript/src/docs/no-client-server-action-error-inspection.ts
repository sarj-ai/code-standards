/** @fileoverview no-client-server-action-error-inspection — the documentation and executable examples of `@sarj/no-client-server-action-error-inspection`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_CLIENT_SERVER_ACTION_ERROR_INSPECTION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not read a caught Server Action error's message or class in a client module.",
  rationale:
    "In production a thrown Server Action error crosses to the client as a generic digest: its message is redacted and its class is lost, so `error.message` and `instanceof` checks in the catch never see the original failure.",
  remediation: "Return a result such as `{ ok: false, error }` from the action and branch on it in the client; keep the catch for unexpected transport failures that need no message.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Only `\"use client\"` modules are checked, and an action is recognised by its import specifier matching `actionModules` (default: a last path segment named `actions`, `*-actions` or `*.actions`, or an `actions` folder below an `app` folder such as `@/app/actions/user`; modules under `store`, `redux`, `reducers`, `slices` or `state` folders are not treated as Server Actions); a Server Action reached through another module name is not seen.",
    "Direct `.message` reads, `instanceof` tests and a destructured `{ message }` on the caught parameter are reported, including through assertions, optional chaining and nested callbacks; copies of the error into another variable are not followed.",
    "A try block is matched only when the action call is the one call, `new` or `throw` in it outside nested functions (calls to `console`, `toast`, `router` and `set...` state setters are ignored), so a catch that may hold client-side errors (a parse or fetch beside the action) is left alone, and each catch reports once; a `.catch()` handler is matched when it follows an action call, optionally through `.then()`.",
  ],
  examples: [
    {
      id: "result-branch",
      title: "Branch on a returned result",
      outcome: "no-match",
      files: [{
        path: "src/form.tsx",
        source: "\"use client\";\nimport { save } from \"./actions\";\n\nexport async function submit(): Promise<void> {\n  const result = await save();\n  if (!result.ok) show(result.error);\n}\n",
      }],
      focusPath: "src/form.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "catch-reads-message",
      title: "Catch reads the redacted message",
      outcome: "match",
      files: [{
        path: "src/form.tsx",
        source: "\"use client\";\nimport { save } from \"./actions\";\n\nexport async function submit(): Promise<void> {\n  try {\n    await save();\n  } catch (error) {\n    show(error instanceof Error ? error.message : \"failed\");\n  }\n}\n",
      }],
      focusPath: "src/form.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
