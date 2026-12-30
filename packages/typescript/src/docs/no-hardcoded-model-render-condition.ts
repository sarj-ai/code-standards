/** @fileoverview no-hardcoded-model-render-condition — the documentation and executable examples of `@sarj/no-hardcoded-model-render-condition`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_HARDCODED_MODEL_RENDER_CONDITION_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Do not decide JSX rendering or disabling by comparing a model name to a string literal.",
  rationale:
    "A literal model name in a render or `disabled` condition freezes that model's capabilities into the component. When the backend adds or renames a model, the control shows or enables the wrong thing until someone edits the literal.",
  remediation: "Read the capability from model metadata. For a closed model union, a shared Record keyed by every member also makes missing capabilities a type error.",
  category: "maintainability",
  requiresTypeInformation: false,
  limitations: [
    "Checked: the value of `disabled`, `hidden` and `readOnly` (configurable with `attributes`), and the `&&` left side or ternary test of an expression child. A comparison inside a nested function is not followed.",
    "A compared value counts when it is `model`, `modelId`, `modelName`, `modelSlug`, a `selected`, `current`, `active`, `chosen`, `picked`, `default` or `effective` form of them (`selectedModel`), or `model.id`, `model.name` and `model.model`. A bare `x.model` counts only when `x` looks like settings (`config`, `props`, `state`, `form`, `agent` and similar), so `car.model`, `viewModel` and `pricingModel` do not. Set `names` to include other names such as `provider`, which is off by default because a union of provider forms legitimately switches on it.",
    "`===`, `!==`, `==`, `!=` against a non-empty string literal, `model.startsWith(\"gpt-\")` (also `endsWith` and `includes`), and `LIST.includes(model)` where `LIST` is an inline array or a const array of string literals with at least one nonblank name, are checked. A const boolean initialised from such a comparison is followed when the condition reads it.",
  ],
  examples: [
    {
      id: "capability-flag",
      title: "Branch on a capability from metadata",
      outcome: "no-match",
      files: [{ path: "src/picker.tsx", source: "export function Picker({ model }: { model: { supportsStreaming: boolean } }) {\n  return <button disabled={!model.supportsStreaming}>Voice</button>;\n}\n" }],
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
