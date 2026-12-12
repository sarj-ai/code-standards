/** @fileoverview no-mirroring-query-data-in-state — the documentation and executable examples of `@sarj/no-mirroring-query-data-in-state`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MIRRORING_QUERY_DATA_IN_STATE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not mirror TanStack Query data into local useState inside an effect.",
  rationale: "Copying query data from useQuery, useSuspenseQuery, useInfiniteQuery, getQueryData, or takeQueryData into useState inside useEffect or useLayoutEffect duplicates server state, causes stale snapshots on refetch, and triggers extra renders.",
  remediation: "Read server data directly from useQuery / useSuspenseQuery and derive transformed views during render rather than synchronizing into useState.",
  category: "correctness",
  limitations: [
    "Inspects components and hooks that declare both useState and useEffect/useLayoutEffect and copy bindings from useQuery, useSuspenseQuery, useInfiniteQuery, useQueries, getQueryData, or takeQueryData into a state setter.",
    "Does not track data copied across separate helper modules or custom query wrapper hooks with non-standard names.",
  ],
  examples: [
    {
      id: "read-query-directly",
      title: "Read server state directly from useQuery",
      outcome: "no-match",
      files: [
        {
          path: "src/components/user-list.tsx",
          source: "import { useQuery } from '@tanstack/react-query';\n\nexport function UserList() {\n  const { data: users = [] } = useQuery({ queryKey: ['users'], queryFn: fetchUsers });\n  return <ul>{users.map((u) => <li key={u.id}>{u.name}</li>)}</ul>;\n}\n",
        },
      ],
      focusPath: "src/components/user-list.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "mirror-query-data-in-effect",
      title: "Do not copy query data into useState in useEffect",
      outcome: "match",
      files: [
        {
          path: "src/components/user-list.tsx",
          source: "import { useEffect, useState } from 'react';\nimport { useQuery } from '@tanstack/react-query';\n\nexport function UserList() {\n  const { data } = useQuery({ queryKey: ['users'], queryFn: fetchUsers });\n  const [users, setUsers] = useState([]);\n  useEffect(() => {\n    if (data) setUsers(data);\n  }, [data]);\n  return <ul>{users.map((u) => <li key={u.id}>{u.name}</li>)}</ul>;\n}\n",
        },
      ],
      focusPath: "src/components/user-list.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
