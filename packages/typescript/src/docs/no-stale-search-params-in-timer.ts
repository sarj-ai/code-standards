/** @fileoverview no-stale-search-params-in-timer — the documentation and executable examples of `@sarj/no-stale-search-params-in-timer`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_STALE_SEARCH_PARAMS_IN_TIMER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not read a render's search params binding inside a timer or debounce callback, where it may be stale.",
  rationale:
    "A callback passed to `setTimeout`, `setInterval` or a debounce helper keeps the `useSearchParams()` value of the render that created it. When it fires after the URL changed, any read of that binding sees the old value, and a URL built from it silently drops the newer filters.",
  remediation: "Read the live URL inside the callback, for example `new URLSearchParams(window.location.search)`, or keep the latest value in a ref.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Only a binding declared as `const x = useSearchParams()` with the hook imported from `next/navigation` is tracked; copies, destructuring and values derived outside the callback are not followed.",
    "Callbacks given to `setTimeout`, `setInterval`, their `window` forms and the configured `debounceFunctions` (default `debounce`, `throttle`; hooks such as `useDebouncedCallback` call the latest callback and are not checked unless configured) are checked, as are same-file functions passed by name.",
    "A timer created inside an effect, `useMemo` or `useCallback` that lists the binding, or a value derived from it, in its dependency array is accepted, because the hook runs again when the value changes.",
  ],
  examples: [
    {
      id: "live-location",
      title: "Read the live URL inside the timer",
      outcome: "no-match",
      files: [{
        path: "src/filters.tsx",
        source: "import { useRouter, useSearchParams } from \"next/navigation\";\n\nexport function Filters() {\n  const params = useSearchParams();\n  const router = useRouter();\n  const apply = () => {\n    setTimeout(() => {\n      const next = new URLSearchParams(window.location.search);\n      router.replace(`?${next.toString()}`);\n    }, 300);\n  };\n  return <input defaultValue={params.get(\"q\") ?? \"\"} onChange={apply} />;\n}\n",
      }],
      focusPath: "src/filters.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "stale-binding",
      title: "Timer reads the render's binding",
      outcome: "match",
      files: [{
        path: "src/filters.tsx",
        source: "import { useRouter, useSearchParams } from \"next/navigation\";\n\nexport function Filters() {\n  const params = useSearchParams();\n  const router = useRouter();\n  const apply = () => {\n    setTimeout(() => {\n      router.replace(`?${params.toString()}`);\n    }, 300);\n  };\n  return <input defaultValue={params.get(\"q\") ?? \"\"} onChange={apply} />;\n}\n",
      }],
      focusPath: "src/filters.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
