import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-use-over-promise-effect.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-use-over-promise-effect", rule, {
  valid: [
    {
      name: "uses React 19 use() directly",
      filename: "src/app/filters.tsx",
      code: "import { use } from 'react'; export function Filters({ orgs }: { orgs: Promise<string[]> }) { const list = use(orgs); return <div>{list.length}</div>; }",
    },
    {
      name: "awaits a function call rather than a prop directly",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useState } from 'react'; export function Filters({ orgId }: { orgId: string }) { const [list, setList] = useState([]); useEffect(() => { async function load() { const data = await loadOrgs(orgId); setList(data); } void load(); }, [orgId]); return <div>{list.length}</div>; }",
    },
    {
      name: "prop.then without setState",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useState } from 'react'; export function Filters({ ready }: { ready: Promise<void> }) { const [open] = useState(false); useEffect(() => { void ready.then(() => console.warn(open)); }, [ready, open]); return <div />; }",
    },
    {
      name: "Promise.all of local function calls without prop promises",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useState } from 'react'; export function Filters({ orgId }: { orgId: string }) { const [list, setList] = useState([]); useEffect(() => { void Promise.all([loadOrgs(orgId), loadRoles(orgId)]).then(([orgs]) => setList(orgs)); }, [orgId]); return <div>{list.length}</div>; }",
    },
  ],
  invalid: [
    {
      name: "destructured prop.then setting state in useEffect",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useState } from 'react'; export function Filters({ organizations }: { organizations: Promise<string[]> }) { const [orgs, setOrgs] = useState<string[]>([]); useEffect(() => { let cancelled = false; organizations.then((res) => { if (!cancelled) setOrgs(res); }); return () => { cancelled = true; }; }, [organizations]); return <div>{orgs.length}</div>; }",
      errors: [{ messageId: "preferUseOverPromiseEffect" }],
    },
    {
      name: "async IIFE awaiting destructured Promise prop in useEffect",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useState } from 'react'; export function Filters({ organizations }: { organizations: Promise<string[]> }) { const [orgs, setOrgs] = useState<string[]>([]); useEffect(() => { void (async () => { const res = await organizations; setOrgs(res); })(); }, [organizations]); return <div>{orgs.length}</div>; }",
      errors: [{ messageId: "preferUseOverPromiseEffect" }],
    },
    {
      name: "props object member.then(setState) in useEffect",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useState } from 'react'; export function Filters(props: { organizations: Promise<string[]> }) { const [orgs, setOrgs] = useState<string[]>([]); useEffect(() => { void props.organizations.then(setOrgs); }, [props.organizations]); return <div>{orgs.length}</div>; }",
      errors: [{ messageId: "preferUseOverPromiseEffect" }],
    },
    {
      name: "Promise.all of streamed Promise props with .then in useEffect",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useState } from 'react'; export function Filters({ orgs, roles }: { orgs: Promise<string[]>; roles: Promise<string[]> }) { const [data, setData] = useState<string[]>([]); useEffect(() => { void Promise.all([orgs, roles]).then(([o]) => setData(o)); }, [orgs, roles]); return <div>{data.length}</div>; }",
      errors: [{ messageId: "preferUseOverPromiseEffect" }],
    },
    {
      name: "await Promise.allSettled of streamed Promise props in useEffect",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useState } from 'react'; export function Filters({ orgs, roles }: { orgs: Promise<string[]>; roles: Promise<string[]> }) { const [ready, setReady] = useState(false); useEffect(() => { void (async () => { await Promise.allSettled([orgs, roles]); setReady(true); })(); }, [orgs, roles]); return <div>{String(ready)}</div>; }",
      errors: [{ messageId: "preferUseOverPromiseEffect" }],
    },
    {
      name: "Promise.resolve wrapping streamed Promise prop in useEffect",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useState } from 'react'; export function Filters({ orgs }: { orgs: Promise<string[]> }) { const [list, setList] = useState<string[]>([]); useEffect(() => { void Promise.resolve(orgs).then(setList); }, [orgs]); return <div>{list.length}</div>; }",
      errors: [{ messageId: "preferUseOverPromiseEffect" }],
    },
    {
      name: "streamed Promise prop resolved into useReducer dispatch in useEffect",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useReducer } from 'react'; export function Filters({ orgs }: { orgs: Promise<string[]> }) { const [state, dispatch] = useReducer(reducer, []); useEffect(() => { void orgs.then((items) => dispatch({ type: 'loaded', items })); }, [orgs]); return <div>{state.length}</div>; }",
      errors: [{ messageId: "preferUseOverPromiseEffect" }],
    },
    {
      name: "static computed props['organizations']['then'](setOrgs) with React['useEffect']",
      filename: "src/app/filters.tsx",
      code: "import * as React from 'react'; export function Filters(props: { organizations: Promise<string[]> }) { const [orgs, setOrgs] = React['useState']<string[]>([]); React['useEffect'](() => { void props['organizations']['then'](setOrgs); }, [props]); return <div>{orgs.length}</div>; }",
      errors: [{ messageId: "preferUseOverPromiseEffect" }],
    },
    {
      name: "static computed Promise['all'] on streamed Promise props",
      filename: "src/app/filters.tsx",
      code: "import { useEffect, useState } from 'react'; export function Filters({ orgs, roles }: { orgs: Promise<string[]>; roles: Promise<string[]> }) { const [data, setData] = useState<string[]>([]); useEffect(() => { void Promise['all']([orgs, roles])['then'](([o]) => setData(o)); }, [orgs, roles]); return <div>{data.length}</div>; }",
      errors: [{ messageId: "preferUseOverPromiseEffect" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-use-over-promise-effect"])).resolves.toBeGreaterThan(0);
});
