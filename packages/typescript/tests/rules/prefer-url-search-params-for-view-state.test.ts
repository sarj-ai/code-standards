import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-url-search-params-for-view-state.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("prefer-url-search-params-for-view-state", rule, {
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
    {
      name: "pager inside a row that a list renders is not flagged",
      filename: "src/app/insights/insights-view.tsx",
      code: `import { useState } from 'react';
export function Insights({ insights }) { return <ul>{insights.map((insight) => <InsightRow key={insight.id} insight={insight} />)}</ul>; }
function InsightRow({ insight }) { return <li>{insight.title}<InsightCalls calls={insight.calls} /></li>; }
function InsightCalls({ calls }) { const [page, setPage] = useState(0); return <button type="button" onClick={() => setPage(page + 1)}>{calls[page]}</button>; }`,
    },
    {
      name: "memoized row rendered by flatMap is not flagged",
      filename: "src/app/insights/insights-view.tsx",
      code: `import { memo, useState } from 'react';
const Row = memo(({ row }) => { const [page] = useState(0); return <li>{row.calls[page]}</li>; });
export const Insights = ({ rows }) => <ul>{rows.flatMap((row) => { return [<Row key={row.id} row={row} />]; })}</ul>;`,
    },
    {
      name: "row rendered by a named list callback, with its state in a hook, is not flagged",
      filename: "src/app/insights/insights-view.tsx",
      code: `import { useState } from 'react';
function usePager() { const [page] = useState(0); return page; }
function Row({ row }) { return <li>{row.calls[usePager()]}</li>; }
export function Insights({ rows }) { const renderRow = (row) => <Row key={row.id} row={row} />; return <ul>{rows.map(renderRow)}</ul>; }`,
    },
    {
      name: "rows rendered by Children.map and Array.from are not flagged",
      filename: "src/app/insights/insights-view.tsx",
      code: `import { Children, useState } from 'react';
function First() { const [page] = useState(0); return <li>{page}</li>; }
function Second() { const [page] = useState(0); return <li>{page}</li>; }
export const Insights = ({ children, rows }) => <ul>{Children.map(children, () => <First />)}{Array.from(rows, () => <Second />)}</ul>;`,
    },
    {
      name: "tabs that split one unsaved form are not flagged",
      filename: "src/app/scenarios/scenario-form.tsx",
      code: `import { useState } from 'react'; import { useForm } from 'react-hook-form';
export function ScenarioForm() { const [activeTab, setActiveTab] = useState('scenario'); const form = useForm(); return <form onSubmit={form.handleSubmit(save)}><Tabs value={activeTab} onValueChange={setActiveTab} /></form>; }`,
    },
    {
      name: "a loaded page of data is not a page number",
      filename: "src/components/views/records-view.tsx",
      code: "import { useState } from 'react'; export function RecordsView() { const [page] = useState<RecordsPage | null>(null); const [currentPage] = useState<RecordsPage>(); return <List items={page?.records ?? currentPage?.records} />; }",
    },
  ],
  invalid: [
    {
      name: "a page number, and a tab that starts empty, are flagged",
      filename: "src/components/views/claims-view.tsx",
      code: "import { useState } from 'react'; export function ClaimsView() { const [page] = useState(1); const [currentPage] = useState(0); const [tab] = useState<Tab | null>(null); return <List page={page} first={currentPage} tab={tab} />; }",
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
    {
      name: "tab, currentTab, currentPage, and pageIndex are view state",
      filename: "src/app/admin/organizations/page.tsx",
      code: "import { useState } from 'react'; export function Page() { const [tab] = useState('a'); const [currentTab] = useState('a'); const [currentPage] = useState(1); const [pageIndex] = useState(0); return <div>{tab}{currentTab}{currentPage}{pageIndex}</div>; }",
      errors: Array.from({ length: 4 }, () => ({ messageId: "preferUrlSearchParams" })),
    },
    {
      name: "pager that owns the list is flagged although its rows are mapped",
      filename: "src/app/calls/calls-table.tsx",
      code: `import { useState } from 'react';
export function CallsTable({ calls }) { const [page] = useState(0); return <ul>{calls.slice(page).map((call) => <CallRow key={call.id} call={call} />)}</ul>; }
function CallRow({ call }) { return <li>{call.id}</li>; }`,
      errors: [{ messageId: "preferUrlSearchParams" }],
    },
    {
      name: "component rendered once, and recursively, is flagged",
      filename: "src/app/calls/calls-view.tsx",
      code: `import { useState } from 'react';
export function CallsView() { return <Pager depth={0} />; }
function Pager({ depth }) { const [page] = useState(0); return depth > 1 ? <p>{page}</p> : <Pager depth={depth + 1} />; }`,
      errors: [{ messageId: "preferUrlSearchParams" }],
    },
    {
      name: "tabs outside the form, and filters beside a form, are flagged",
      filename: "src/app/settings/settings-page.tsx",
      code: `import { useState } from 'react'; import { useForm } from 'react-hook-form';
export function SettingsPage() { const [activeTab] = useState('general'); const [statusFilter] = useState('all'); useForm(); return <Tabs value={activeTab}><form>{statusFilter}</form></Tabs>; }`,
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
    {
      name: "tabs in a form without react-hook-form are flagged",
      filename: "src/app/settings/settings-page.tsx",
      code: `import { useState } from 'react'; import { useForm } from './use-form';
export function SettingsPage() { const [activeTab] = useState('general'); useForm(); return <form><Tabs value={activeTab} /></form>; }`,
      errors: [{ messageId: "preferUrlSearchParams" }],
    },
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
