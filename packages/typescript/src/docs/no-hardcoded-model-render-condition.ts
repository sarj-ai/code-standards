/** @fileoverview no-hardcoded-model-render-condition — the documentation and executable examples of `@sarj/no-hardcoded-model-render-condition`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_HARDCODED_MODEL_RENDER_CONDITION_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not decide JSX rendering or disabling by comparing a model name to a string literal.",
  rationale:
    "A literal model name in a render or `disabled` condition freezes that model's capabilities into the component. When the backend adds or renames a model, the control shows or enables the wrong thing until someone edits the literal.",
  remediation: "Read the capability from the model metadata the backend returns and branch on that field.",
  category: "maintainability",
  requiresTypeInformation: false,
  limitations: [
    "Checked: the value of `disabled`, `hidden` and `readOnly` (configurable with `attributes`), and the `&&` left side or ternary test of an expression child. A comparison inside a nested function is not followed.",
    "A compared value counts when its last name is `model`, `modelId`, `modelName` or a camel-case form of them (`selectedModel`). Set `names` to include other names such as `provider`, which is off by default because a union of provider forms legitimately switches on it.",
    "`===`, `!==`, `==`, `!=` against a string literal, and `[\"a\", \"b\"].includes(model)` with literal members, are checked.",
  ],
  examples: [
    {
      id: "capability-flag",
      title: "Branch on a capability from metadata",
      outcome: "no-match",
      files: [{ path: "src/picker.tsx", source: "export function Picker({ model }: { model: { supportsVoice: boolean } }) {\n  return <button disabled={!model.supportsVoice}>Voice</button>;\n}\n" }],
      focusPath: "src/picker.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "model-literal",
      title: "Compare the model name to a literal",
      outcome: "match",
      files: [{ path: "src/picker.tsx", source: "export function Picker({ model }: { model: string }) {\n  return <button disabled={model !== \"model-x\"}>Voice</button>;\n}\n" }],
      focusPath: "src/picker.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
