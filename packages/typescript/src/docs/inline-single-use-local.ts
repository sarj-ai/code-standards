/** @fileoverview inline-single-use-local — Inline a local used only by the next statement. */
import type { RuleDocumentation } from "../documentation.js";

export const INLINE_SINGLE_USE_LOCAL_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Inline a local used only by the next statement.",
  rationale: "A short, computed value used once by the next statement can be read directly at its use site.",
  remediation: "Move the initializer to the use site when doing so preserves evaluation order and typing.",
  category: "style",
  autofix: "safe",
  limitations: [
    "Checks an untyped one-line const in a production function, whose only reference is the direct return value of the next statement. Named arithmetic, conditions, commented boundaries and captured values are kept.",
    "A direct return in a private module-scope function used only as a direct callee, with no overload, explicit return type or comments is the only automatic rewrite. Review other findings for evaluation order or contextual typing.",
  ],
  examples: [
    { id: "temporary-return", title: "The next statement returns the temporary", outcome: "match", files: [{ path: "summary.ts", source: "function readReport(record: RecordInput) {\n  const report = projectReport(record);\n  return report;\n}" }], focusPath: "summary.ts", expectedCount: 1, public: true },
    { id: "direct-return", title: "Return the computed value directly", outcome: "no-match", files: [{ path: "summary.ts", source: "function readReport(record: RecordInput) {\n  return projectReport(record);\n}" }], focusPath: "summary.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
