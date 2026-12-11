/** @fileoverview no-stuck-busy-flag — the documentation and executable examples of `@sarj/no-stuck-busy-flag`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_STUCK_BUSY_FLAG_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Reset a React busy flag in `finally` when the awaited work between the set and the reset can reject.",
  rationale: "`setBusy(true); await action(); setBusy(false);` skips the reset when the action rejects, so the control stays disabled until the component remounts.",
  remediation: "Put the awaited work in `try { … } finally { setBusy(false); }`, or await a call that settles into a result.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Reports a `useState` setter called with `true`, then an `await`, then the same setter called with `false` in the same block, with no `finally` or non-rethrowing `catch` around the `await`.",
    "An awaited `.catch(...)`, `Promise.allSettled(...)`, a call that receives a callback, or a same-module function that catches without rethrowing is treated as settling and is not reported.",
  ],
  examples: [
    { id: "reset-in-finally", title: "Reset the flag in finally", outcome: "no-match", files: [{ path: "src/verify-button.tsx", source: "import { useState } from 'react';\ndeclare function verifyConnector(id: string): Promise<{ ok: boolean }>;\nexport function useVerify(id: string) {\n  const [busy, setBusy] = useState(false);\n  const verify = async () => {\n    setBusy(true);\n    try {\n      return await verifyConnector(id);\n    } finally {\n      setBusy(false);\n    }\n  };\n  return { busy, verify };\n}\n" }], focusPath: "src/verify-button.tsx", expectedCount: 0, public: true },
    { id: "reset-after-await", title: "Do not reset only after the await resolves", outcome: "match", files: [{ path: "src/verify-button.tsx", source: "import { useState } from 'react';\ndeclare function verifyConnector(id: string): Promise<{ ok: boolean }>;\nexport function useVerify(id: string) {\n  const [busy, setBusy] = useState(false);\n  const verify = async () => {\n    setBusy(true);\n    const result = await verifyConnector(id);\n    setBusy(false);\n    return result;\n  };\n  return { busy, verify };\n}\n" }], focusPath: "src/verify-button.tsx", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
