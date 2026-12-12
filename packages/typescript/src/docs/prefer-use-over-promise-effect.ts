/** @fileoverview prefer-use-over-promise-effect — the documentation and executable examples of `@sarj/prefer-use-over-promise-effect`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_USE_OVER_PROMISE_EFFECT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Unwrap streamed Promise props with React 19 use() instead of useEffect and useState.",
  rationale: "Awaiting or calling .then() on a streamed RSC Promise prop inside useEffect and storing the result in useState adds an extra render cycle, requires manual cancellation flags, and bypasses Suspense boundaries.",
  remediation: "Call React 19 `use(promiseProp)` directly during render and wrap the component in a `<Suspense>` boundary.",
  category: "correctness",
  limitations: [
    "Flags effects that directly await a component prop or call `.then(...)` on a component prop while invoking a local `useState` setter.",
    "Does not flag effects that call async functions with prop arguments (e.g. `await fetchItems(id)`).",
  ],
  examples: [
    {
      id: "react-use-promise-prop",
      title: "Unwrap a streamed Promise prop with React 19 use()",
      outcome: "no-match",
      files: [
        {
          path: "src/app/filters.tsx",
          source: "'use client';\nimport { use } from 'react';\n\nexport function OrgFilters({ organizations }: { organizations: Promise<string[]> }) {\n  const list = use(organizations);\n  return <ul>{list.map((name) => <li key={name}>{name}</li>)}</ul>;\n}\n",
        },
      ],
      focusPath: "src/app/filters.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "promise-prop-in-effect",
      title: "Do not resolve a Promise prop into useState inside useEffect",
      outcome: "match",
      files: [
        {
          path: "src/app/filters.tsx",
          source: "'use client';\nimport { useEffect, useState } from 'react';\n\nexport function OrgFilters({ organizations }: { organizations: Promise<string[]> }) {\n  const [list, setList] = useState<string[]>([]);\n  useEffect(() => {\n    organizations.then((result) => {\n      setList(result);\n    });\n  }, [organizations]);\n  return <ul>{list.map((name) => <li key={name}>{name}</li>)}</ul>;\n}\n",
        },
      ],
      focusPath: "src/app/filters.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
