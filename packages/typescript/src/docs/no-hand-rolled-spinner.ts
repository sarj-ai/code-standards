/** @fileoverview no-hand-rolled-spinner — the documentation and executable examples of `@sarj/no-hand-rolled-spinner`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_HAND_ROLLED_SPINNER_DOCUMENTATION = {
  summary: "Disallow hand-built loading spinners, including border rings and spinning icons, outside the design-system implementation.",
  rationale: "One-off loading indicators duplicate a shared primitive and let accessibility and styling diverge.",
  remediation: "Render the design-system Spinner component instead.",
  category: "maintainability",
  limitations: ["The rule checks static classes, including unconditional string arguments of cn, clsx, cx and twMerge. It checks unprefixed and motion-safe animation on elements other than Spinner. Border rings may use another variant when all ring utilities are unprefixed or share that variant. A later spread makes the class list unknown. Tests, stories, generated files, and the design-system implementation are excluded."],
  examples: [
    { id: "design-system-spinner", title: "Use the shared spinner", outcome: "no-match", files: [{ path: "src/loading-state.tsx", source: '<Spinner className="size-4" />' }], focusPath: "src/loading-state.tsx", expectedCount: 0, public: true },
    { id: "border-ring-spinner", title: "Do not rebuild a spinner", outcome: "match", files: [{ path: "src/loading-state.tsx", source: '<div className="size-4 animate-spin rounded-full border-2 border-t-transparent" />' }], focusPath: "src/loading-state.tsx", expectedCount: 1, public: true },
    { id: "shared-icon-spinner", scenarioId: "loading-icon", title: "Render the shared loading indicator", outcome: "no-match", files: [{ path: "src/loading-state.tsx", source: '<Spinner className="size-3.5" />' }], focusPath: "src/loading-state.tsx", expectedCount: 0, public: true },
    { id: "spinning-icon", scenarioId: "loading-icon", title: "Use Spinner for a loading icon", outcome: "match", files: [{ path: "src/loading-state.tsx", source: '<Loader2 className="size-4 motion-safe:animate-spin" />' }], focusPath: "src/loading-state.tsx", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
