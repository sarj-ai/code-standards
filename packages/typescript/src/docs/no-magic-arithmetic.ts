/** @fileoverview no-magic-arithmetic — Name nontrivial numeric factors and timing limits. */
import type { RuleDocumentation } from "../documentation.js";

export const NO_MAGIC_ARITHMETIC_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Name nontrivial numeric factors and timing limits.",
  rationale: "A conversion, frame size or delay without a name leaves its units and purpose implicit.",
  remediation: "Extract a constant or use validated configuration. Reuse an existing name for the same factor or interval. Preserve multiplication order when the input can be fractional.",
  category: "maintainability",
  limitations: [
    "Checks numeric delays in source-resolved timers and chained clock factors used in a Date constructor inside production functions.",
    "Also checks 86_400_000 in offsets from direct Date.parse or Date.now calls and as the divisor of a difference between those calls. It does not infer timestamps from variable names.",
    "Named constants, const-asserted tables, defaults and the trivial numbers -2, -1, 0, 1 and 2 are accepted.",
  ],
  examples: [
    { id: "unnamed-clock-scale", title: "An unnamed factor hides the scale", outcome: "match", files: [{ path: "clock.ts", source: "function earlier(now: Date, hours: number): Date { return new Date(now.getTime() - hours * 60 * 60 * 1000); }" }], focusPath: "clock.ts", expectedCount: 3, public: true },
    { id: "named-clock-scale", title: "The named factor carries the unit", outcome: "no-match", files: [{ path: "clock.ts", source: "const MINUTES_PER_HOUR = 60; const SECONDS_PER_MINUTE = 60; const MILLISECONDS_PER_SECOND = 1000; function earlier(now: Date, hours: number): Date { return new Date(now.getTime() - hours * MINUTES_PER_HOUR * SECONDS_PER_MINUTE * MILLISECONDS_PER_SECOND); }" }], focusPath: "clock.ts", expectedCount: 0, public: true },
  ],
} as const satisfies RuleDocumentation;
