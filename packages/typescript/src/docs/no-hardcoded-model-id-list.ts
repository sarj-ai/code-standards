/** @fileoverview no-hardcoded-model-id-list — the documentation and executable examples of `@sarj/no-hardcoded-model-id-list`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_HARDCODED_MODEL_ID_LIST_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not hardcode a literal array of model ids.",
  rationale:
    "A literal list of model ids is a second source of truth. It goes stale when a model is added, renamed or retired, and the interface offers a model that no longer exists or hides a new one.",
  remediation: "Fetch the available models from the backend, or keep a single catalog module and list it in `allowedPaths`.",
  category: "maintainability",
  requiresTypeInformation: false,
  limitations: [
    "An array is reported when at least `minimumIds` (default 2) of its elements are string literals starting with a configured prefix (default `gpt-`, `claude-`, `gemini-`).",
    "Test and generated files are skipped. Ids held in an object, a Set argument built from variables, or spread from another list are not checked.",
  ],
  examples: [
    {
      id: "fetched-list",
      title: "Use the list the backend returns",
      outcome: "no-match",
      files: [{ path: "src/models.ts", source: "export function pick(models: readonly string[]): string | undefined {\n  return models[0];\n}\n" }],
      focusPath: "src/models.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "model-id-array",
      title: "List model ids by hand",
      outcome: "match",
      files: [{ path: "src/models.ts", source: "export const MODELS = [\"gpt-5\", \"gpt-5-mini\"];\n" }],
      focusPath: "src/models.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
