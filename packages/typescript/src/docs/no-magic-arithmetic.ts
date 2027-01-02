/** @fileoverview no-magic-arithmetic — Name nontrivial numeric factors and timing limits. */
import type { RuleDocumentation } from "../documentation.js";

export const NO_MAGIC_ARITHMETIC_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Name nontrivial numeric factors and timing limits.",
  rationale: "A conversion, frame size or delay without a name leaves its units and purpose implicit.",
  remediation: "Extract a constant or use validated configuration. Reuse an existing name for the same factor or interval. Preserve multiplication order when the input can be fractional.",
  category: "maintainability",
  limitations: [
    "Checks numeric delays in source-resolved timers (including local immutable setTimeout Promise wrappers) and timing arithmetic inside production functions and module top-level code.",
    "A product gets its report on the amount, such as 30 in 30 * 24 * 60 * 60 * 1000. Standard time factors (24, 60, 1000, 3600, 60_000, 86_400, 3_600_000 and 86_400_000) are accepted beside an amount, and beside an operand whose name has its unit, such as hours or OFFSET_H. A constant for the unit itself, such as HOUR_MS or MINUTES_PER_HOUR, names no amount, and neither does a name beside another number, such as days - 30. Otherwise the first one is reported.",
    "Also checks millisecond and Unix-seconds offsets (including pre-multiplied minute multiples), elapsed divisions, elapsed comparisons, and timestamp steps anchored on Date.now, Date.parse, Date.UTC, .getTime(), their / 1000 Unix-seconds conversions, or local immutable const bindings initialized from them or their differences (including closures capturing outer local const bindings). It does not infer timestamps from variable names.",
    "Named constants, const-asserted tables, class declarations, defaults and the trivial numbers -2, -1, 0, 1 and 2 are accepted.",
  ],
  examples: [
    { id: "unnamed-clock-scale", title: "The amount has no name", outcome: "match", files: [{ path: "clock.ts", source: "function expired(now: Date): Date { return new Date(now.getTime() - 30 * 24 * 60 * 60 * 1000); }" }], focusPath: "clock.ts", expectedCount: 1, public: true },
    { id: "named-clock-scale", title: "The name carries the amount and its unit", outcome: "no-match", files: [{ path: "clock.ts", source: "const RETENTION_DAYS = 30; function expired(now: Date): Date { return new Date(now.getTime() - RETENTION_DAYS * 24 * 60 * 60 * 1000); }" }], focusPath: "clock.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
