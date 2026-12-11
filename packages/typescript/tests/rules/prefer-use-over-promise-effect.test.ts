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
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-use-over-promise-effect"])).resolves.toBeGreaterThan(0);
});
