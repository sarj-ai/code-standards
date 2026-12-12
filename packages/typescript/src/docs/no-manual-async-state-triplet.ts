/** @fileoverview no-manual-async-state-triplet — the documentation and executable examples of `@sarj/no-manual-async-state-triplet`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MANUAL_ASYNC_STATE_TRIPLET_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Replace manual data, loading, and error useState triplets driven by async useEffect with RSC, use(), or TanStack Query.",
  rationale: "Hand-rolling data, loading, and error useState hooks around an async useEffect invites race conditions, stale closures, duplicate requests, and missing caching or retries.",
  remediation: "Load data in a Server Component, unwrap a streamed promise with React 19 `use()`, or use TanStack Query (`useQuery` / `useMutation`) or `useActionState`.",
  category: "maintainability",
  limitations: [
    "Flags components or hooks that declare loading, error, and data useState slots and update them inside an async useEffect or useLayoutEffect.",
    "Does not flag synchronous effects or components that use TanStack Query or useActionState.",
  ],
  examples: [
    {
      id: "tanstack-query-loader",
      title: "Manage async server state with useQuery",
      outcome: "no-match",
      files: [
        {
          path: "src/components/voice-picker.tsx",
          source: "import { useQuery } from '@tanstack/react-query';\n\nexport function VoicePicker() {\n  const { data = [], isLoading, error } = useQuery({ queryKey: ['voices'], queryFn: loadVoices });\n  if (isLoading) return <p>Loading</p>;\n  if (error) return <p>Failed</p>;\n  return <ul>{data.map((v) => <li key={v.id}>{v.name}</li>)}</ul>;\n}\n",
        },
      ],
      focusPath: "src/components/voice-picker.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "manual-async-triplet",
      title: "Do not hand-roll data, loading, and error state in an async useEffect",
      outcome: "match",
      files: [
        {
          path: "src/components/voice-picker.tsx",
          source: "import { useEffect, useState } from 'react';\n\nexport function VoicePicker() {\n  const [voices, setVoices] = useState([]);\n  const [isLoading, setIsLoading] = useState(true);\n  const [error, setError] = useState<string | null>(null);\n  useEffect(() => {\n    let cancelled = false;\n    async function run() {\n      setIsLoading(true);\n      try {\n        const result = await loadVoices();\n        if (!cancelled) setVoices(result);\n      } catch (err) {\n        if (!cancelled) setError(String(err));\n      } finally {\n        if (!cancelled) setIsLoading(false);\n      }\n    }\n    void run();\n    return () => { cancelled = true; };\n  }, []);\n  return <div>{isLoading ? 'Loading' : error ?? voices.length}</div>;\n}\n",
        },
      ],
      focusPath: "src/components/voice-picker.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
