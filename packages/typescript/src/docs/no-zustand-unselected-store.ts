/** @fileoverview no-zustand-unselected-store — the documentation and executable examples of `@sarj/no-zustand-unselected-store`. */

import type { RuleDocumentation } from "../documentation.js";

const PACKAGE = { path: "package.json", source: "{\"private\":true,\"dependencies\":{\"zustand\":\"5.0.0\"}}" } as const;

export const NO_ZUSTAND_UNSELECTED_STORE_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Require a selector argument when calling Zustand store hooks.",
  rationale:
    "Calling a Zustand store hook with zero arguments subscribes the component to every key in the store, causing cascading re-renders whenever unrelated state changes.",
  remediation:
    "Pass an atomic selector (`useAuthStore((state) => state.user)`) or group multi-field picks with `useShallow` from `zustand/react/shallow`.",
  category: "performance",
  requiresTypeInformation: false,
  limitations: [
    "Detects zero-argument calls and single-argument selectors returning a fresh object or array literal without `useShallow` on hooks initialized via `create`/`createWithEqualityFn` or `use*Store` hooks imported from local `store`/`stores` modules in a package whose nearest `package.json` declares `zustand`.",
    "Non-reactive static reads such as `useAuthStore.getState()` and test files are ignored.",
  ],
  examples: [
    {
      id: "selected-zustand-store",
      title: "Select only the required state slice",
      outcome: "no-match",
      files: [PACKAGE, {
        path: "src/header.tsx",
        source: "import { useAuthStore } from \"@/stores/auth\";\n\nexport function Header() {\n  const user = useAuthStore((state) => state.user);\n  return <span>{user?.name}</span>;\n}\n",
      }],
      focusPath: "src/header.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unselected-zustand-store",
      title: "Subscribe to the entire Zustand store",
      outcome: "match",
      files: [PACKAGE, {
        path: "src/header.tsx",
        source: "import { useAuthStore } from \"@/stores/auth\";\n\nexport function Header() {\n  const { user } = useAuthStore();\n  return <span>{user?.name}</span>;\n}\n",
      }],
      focusPath: "src/header.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
