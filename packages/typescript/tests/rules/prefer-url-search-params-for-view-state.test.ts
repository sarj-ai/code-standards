import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-url-search-params-for-view-state.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-url-search-params-for-view-state", rule, {
  valid: [
    {
      name: "reads activeTab from searchParams",
      filename: "src/app/admin/organization-tabs.tsx",
      code: "import { useSearchParams } from 'next/navigation'; export function OrgTabs() { const sp = useSearchParams(); const activeTab = sp.get('tab') ?? 'overview'; return <div>{activeTab}</div>; }",
    },
    {
      name: "ephemeral modal open state is not flagged",
      filename: "src/app/admin/users-table.tsx",
      code: "import { useState } from 'react'; export function UsersTable() { const [isDialogOpen, setIsDialogOpen] = useState(false); return <div>{String(isDialogOpen)}</div>; }",
    },
    {
      name: "initialized from prop rather than literal is skipped",
      filename: "src/app/admin/organization-tabs.tsx",
      code: "import { useState } from 'react'; export function OrgTabs({ initialTab }: { initialTab: string }) { const [activeTab] = useState(initialTab); return <div>{activeTab}</div>; }",
    },
    {
      name: "UI primitive library component is exempt",
      filename: "src/components/ui/tabs.tsx",
      code: "import { useState } from 'react'; export function Tabs() { const [activeTab] = useState('first'); return <div>{activeTab}</div>; }",
    },
    {
      name: "non-route non-view helper component is exempt",
      filename: "src/components/audio-player.tsx",
      code: "import { useState } from 'react'; export function AudioPlayer() { const [period] = useState(100); return <div>{period}</div>; }",
    },
  ],
  invalid: [
    {
      name: "activeTab in route component",
      filename: "src/app/admin/organizations/organization-tabs.tsx",
      code: "import { useState } from 'react'; export function OrgTabs() { const [activeTab, setActiveTab] = useState('overview'); return <button type='button' onClick={() => setActiveTab('billing')}>{activeTab}</button>; }",
      errors: [{ messageId: "preferUrlSearchParams" }],
    },
    {
      name: "sortBy and sortOrder in table component",
      filename: "src/components/admin/thresholds-table.tsx",
      code: "import { useState } from 'react'; export function ThresholdsTable() { const [sortBy] = useState('name'); const [sortOrder] = useState<'asc' | 'desc'>('asc'); return <div>{sortBy}{sortOrder}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
    {
      name: "statusFilter and period in TanStack route",
      filename: "src/routes/_authenticated/analytics/index.tsx",
      code: "import { useState } from 'react'; export function Analytics() { const [statusFilter] = useState('all'); const [period] = useState('7d'); return <div>{statusFilter}{period}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
    {
      name: "activeTab initialized with static template literal",
      filename: "src/app/admin/organizations/organization-tabs.tsx",
      code: "import { useState } from 'react'; export function OrgTabs() { const [activeTab] = useState(`overview`); return <div>{activeTab}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }],
    },
    {
      name: "computed React['useState'] with static literal",
      filename: "src/app/admin/organizations/organization-tabs.tsx",
      code: "import * as React from 'react'; export function OrgTabs() { const [activeTab] = React['useState']('overview'); return <div>{activeTab}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }],
    },
    {
      name: "lazy static initializer arrow and block function",
      filename: "src/app/admin/organizations/organization-tabs.tsx",
      code: "import { useState } from 'react'; export function OrgTabs() { const [activeTab] = useState(() => 'overview'); const [period] = useState(() => { return '7d'; }); return <div>{activeTab}{period}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-url-search-params-for-view-state"])).resolves.toBeGreaterThan(0);
});
