/** @fileoverview no-unhandled-clipboard-write — source-owned documentation and executable examples. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNHANDLED_CLIPBOARD_WRITE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Handle browser clipboard rejections in JSX click handlers.",
  rationale:
    "The button dispatches the click without consuming the callback result. If the browser denies clipboard access, an unhandled rejection can leave the user with no recovery feedback.",
  remediation:
    "Write to the clipboard during the click. Await the write inside a local try/catch or attach a rejection handler. Offer a recovery path such as manually copying the visible text.",
  category: "correctness",
  requiresTypeInformation: true,
  limitations: [
    "Checks direct returns and top-level awaits in inline onClick callbacks on native JSX buttons and explicitly configured imports. Named handlers, nested control flow and floating statements are outside its scope.",
    "Configure components as module/export pairs only when those components discard the callback result. Custom rendering props and uncertain spreads on configured components cause the rule to abstain.",
    "Requires the DOM clipboard declarations. Locally shadowed navigator values and uncertain effective onClick attributes are skipped.",
  ],
  references: ["https://developer.mozilla.org/en-US/docs/Web/API/Clipboard/writeText"],
  examples: [
    {
      id: "local-recovery",
      title: "Offer recovery when the clipboard is denied",
      outcome: "no-match",
      files: [{
        path: "src/copy.tsx",
        source: '<button type="button" onClick={async () => { try { await navigator.clipboard.writeText("example"); } catch { showManualCopyHint(); } }}>Copy</button>',
      }],
      focusPath: "src/copy.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "discarded-rejection",
      title: "Return a clipboard write from an inline click callback",
      outcome: "match",
      files: [{
        path: "src/copy.tsx",
        source: '<button type="button" onClick={() => navigator.clipboard.writeText("example")}>Copy</button>',
      }],
      focusPath: "src/copy.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
