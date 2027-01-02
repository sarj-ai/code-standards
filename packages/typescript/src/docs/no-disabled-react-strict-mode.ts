/** @fileoverview no-disabled-react-strict-mode — the documentation and executable examples of `@sarj/no-disabled-react-strict-mode`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_DISABLED_REACT_STRICT_MODE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not disable React Strict Mode in Next.js config.",
  rationale:
    "Next.js App Router enables React Strict Mode by default (`reactStrictMode: true`) to surface impure renders, missing `useEffect` cleanups, and unsafe ref patterns during development. Explicitly setting `reactStrictMode: false` turns off those development-only checks with no production runtime benefit, allowing lifecycle and hydration defects to reach production unnoticed.",
  remediation:
    "Remove `reactStrictMode: false` (App Router defaults to `true`) or set `reactStrictMode: true`, and fix any effect cleanup or impure-render bugs that Strict Mode surfaces during development.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Only inspects Next.js configuration files named `next.config.{js,mjs,cjs,ts,mts}`.",
    "Only flags a literal `reactStrictMode: false` (including through single-assignment variables, spreads, wrapper calls, factory functions, and `as`/`satisfies` wrappers); dynamic expressions and post-declaration mutations such as `config.reactStrictMode = false` are not reported.",
  ],
  references: [
    "https://nextjs.org/docs/app/api-reference/config/next-config-js/reactStrictMode",
    "https://react.dev/reference/react/StrictMode",
  ],
  examples: [
    {
      id: "strict-mode-disabled",
      scenarioId: "next-config-strict-mode",
      title: "Explicitly disabling React Strict Mode hides development checks",
      outcome: "match",
      files: [
        {
          path: "next.config.ts",
          source:
            'import type { NextConfig } from "next";\n\nconst nextConfig: NextConfig = {\n  reactStrictMode: false,\n};\n\nexport default nextConfig;\n',
        },
      ],
      focusPath: "next.config.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "strict-mode-default",
      scenarioId: "next-config-strict-mode",
      title: "Keep React Strict Mode enabled (the App Router default)",
      outcome: "no-match",
      files: [
        {
          path: "next.config.ts",
          source:
            'import type { NextConfig } from "next";\n\nconst nextConfig: NextConfig = {\n  reactStrictMode: true,\n};\n\nexport default nextConfig;\n',
        },
      ],
      focusPath: "next.config.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
