import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-mirroring-query-data-in-state.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-mirroring-query-data-in-state", rule, {
  valid: [
    {
      name: "reads directly from useQuery without mirroring",
      filename: "src/components/users.tsx",
      code: "import { useQuery } from '@tanstack/react-query'; export function Users() { const { data = [] } = useQuery(opts); return <div>{data.length}</div>; }",
    },
    {
      name: "effect sets non-query local UI state",
      filename: "src/components/users.tsx",
      code: "import { useEffect, useState } from 'react'; import { useQuery } from '@tanstack/react-query'; export function Users({ open }: { open: boolean }) { const { data } = useQuery(opts); const [ready, setReady] = useState(false); useEffect(() => { if (open) setReady(true); }, [open]); return <div>{ready ? data : null}</div>; }",
    },
    {
      name: "setter called in event handler rather than effect",
      filename: "src/components/users.tsx",
      code: "import { useState } from 'react'; import { useQuery } from '@tanstack/react-query'; export function Users() { const { data } = useQuery(opts); const [draft, setDraft] = useState(''); return <button type='button' onClick={() => setDraft(data?.name ?? '')}>Reset</button>; }",
    },
  ],
  invalid: [
    {
      name: "mirrors destructured useQuery data in useEffect",
      filename: "src/components/users.tsx",
      code: "import { useEffect, useState } from 'react'; import { useQuery } from '@tanstack/react-query'; export function Users() { const { data } = useQuery(opts); const [items, setItems] = useState([]); useEffect(() => { if (data) setItems(data); }, [data]); return <div>{items.length}</div>; }",
      errors: [{ messageId: "noMirroringQueryData" }],
    },
    {
      name: "mirrors query.data property in useEffect",
      filename: "src/components/users.tsx",
      code: "import { useEffect, useState } from 'react'; import { useSuspenseQuery } from '@tanstack/react-query'; export function Users() { const query = useSuspenseQuery(opts); const [items, setItems] = useState([]); useEffect(() => { setItems(query.data); }, [query.data]); return <div>{items.length}</div>; }",
      errors: [{ messageId: "noMirroringQueryData" }],
    },
    {
      name: "mirrors takeQueryData inside useLayoutEffect",
      filename: "src/components/approval.tsx",
      code: "import { useLayoutEffect, useState } from 'react'; export function Approval() { const [approval, setApproval] = useState(null); useLayoutEffect(() => { const cached = takeQueryData(['approval']); if (cached) setApproval(cached); }, []); return <div>{approval}</div>; }",
      errors: [{ messageId: "noMirroringQueryData" }],
    },
    {
      name: "mirrors queryClient.getQueryData directly in setter",
      filename: "src/components/approval.tsx",
      code: "import { useEffect, useState } from 'react'; export function Approval({ queryClient }: any) { const [item, setItem] = useState(null); useEffect(() => { setItem(queryClient.getQueryData(['item'])); }, [queryClient]); return <div>{item}</div>; }",
      errors: [{ messageId: "noMirroringQueryData" }],
    },
    {
      name: "mirrors query data derived into a component-level const binding in useEffect",
      filename: "src/components/users.tsx",
      code: "import { useEffect, useState } from 'react'; import { useQuery } from '@tanstack/react-query'; export function Users() { const query = useQuery(opts); const rows = query.data?.rows ?? []; const [items, setItems] = useState([]); useEffect(() => { setItems(rows); }, [rows]); return <div>{items.length}</div>; }",
      errors: [{ messageId: "noMirroringQueryData" }],
    },
    {
      name: "mirrors query data copied to a local const inside useEffect",
      filename: "src/components/users.tsx",
      code: "import { useEffect, useState } from 'react'; import { useQuery } from '@tanstack/react-query'; export function Users() { const query = useQuery(opts); const [items, setItems] = useState([]); useEffect(() => { const rows = query.data; if (rows) setItems(rows); }, [query.data]); return <div>{items.length}</div>; }",
      errors: [{ messageId: "noMirroringQueryData" }],
    },
    {
      name: "mirrors query data into useReducer dispatch inside useEffect",
      filename: "src/components/users.tsx",
      code: "import { useEffect, useReducer } from 'react'; import { useQuery } from '@tanstack/react-query'; export function Users() { const { data } = useQuery(opts); const [state, dispatch] = useReducer(reducer, []); useEffect(() => { if (data) dispatch({ type: 'set', data }); }, [data]); return <div>{state.length}</div>; }",
      errors: [{ messageId: "noMirroringQueryData" }],
    },
    {
      name: "mirrors rest-destructured query data inside useEffect",
      filename: "src/components/users.tsx",
      code: "import { useEffect, useState } from 'react'; import { useQuery } from '@tanstack/react-query'; export function Users() { const { data } = useQuery(opts); const [restState, setRestState] = useState({}); useEffect(() => { if (data) { const { id, ...rest } = data; setRestState(rest); } }, [data]); return <div>{String(restState)}</div>; }",
      errors: [{ messageId: "noMirroringQueryData" }],
    },
    {
      name: "mirrors static computed query['data'] and React['useEffect']",
      filename: "src/components/users.tsx",
      code: "import * as React from 'react'; import * as TanStack from '@tanstack/react-query'; export function Users() { const query = TanStack['useQuery'](opts); const [items, setItems] = React['useState']([]); React['useEffect'](() => { setItems(query['data']); }, [query]); return <div>{items.length}</div>; }",
      errors: [{ messageId: "noMirroringQueryData" }],
    },
    {
      name: "mirrors static computed destructured ['data'] from useQuery",
      filename: "src/components/users.tsx",
      code: "import { useEffect, useState } from 'react'; import { useQuery } from '@tanstack/react-query'; export function Users() { const { ['data']: rows } = useQuery(opts); const [items, setItems] = useState([]); useEffect(() => { if (rows) setItems(rows); }, [rows]); return <div>{items.length}</div>; }",
      errors: [{ messageId: "noMirroringQueryData" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-mirroring-query-data-in-state"])).resolves.toBeGreaterThan(0);
});
