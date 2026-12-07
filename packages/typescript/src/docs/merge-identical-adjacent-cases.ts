/** @fileoverview merge-identical-adjacent-cases — Document shared terminal switch bodies. */

import type { RuleDocumentation } from "../documentation.js";

export const MERGE_IDENTICAL_ADJACENT_CASES_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Share one terminal body between adjacent switch cases with identical handling.",
  rationale: "Adjacent labels with the same terminal behavior can share one body. Shared handling prevents the cases from drifting apart.",
  remediation: "Place the case labels together and keep the final body.",
  category: "maintainability",
  autofix: "safe",
  limitations: [
    "Checks consecutive literal cases with one identical literal return, bare return, break or continue. The fix removes redundant statements so each label falls through to the same terminal statement.",
    "Cases containing comments, complex expressions, ambiguous reads, default cases and bodies with declarations are outside the check. Extra expressions can depend on the original case's narrow type.",
  ],
  examples: [
    {
      id: "duplicate-case-return",
      title: "Share the same label for queued and running jobs",
      outcome: "match",
      files: [{ path: "src/job.ts", source: "function label(phase: string) { switch (phase) { case 'queued': return 'active'; case 'running': return 'active'; default: return 'idle'; } }" }],
      fixedFiles: [{ path: "src/job.ts", source: "function label(phase: string) { switch (phase) { case 'queued': case 'running': return 'active'; default: return 'idle'; } }" }],
      focusPath: "src/job.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "shared-case-return",
      title: "Use one body for both active phases",
      outcome: "no-match",
      files: [{ path: "src/job.ts", source: "function label(phase: string) { switch (phase) { case 'queued': case 'running': return 'active'; default: return 'idle'; } }" }],
      focusPath: "src/job.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
