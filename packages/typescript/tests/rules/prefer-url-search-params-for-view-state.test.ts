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
    {
      name: "UI-visibility, predicate, and draft *Filter prefixes are not flagged",
      filename: "src/app/insights/page.tsx",
      code: "import { useState } from 'react'; export function InsightsPage() { const [openFilter] = useState<'months' | null>(null); const [showFilter] = useState<'basic' | null>(null); const [isFilter] = useState<string | null>(null); const [hasFilter] = useState('none'); const [editingFilter] = useState<string | null>(null); const [draftFilter] = useState(''); const [pendingFilter] = useState<string | null>(null); return <div>{openFilter}{showFilter}{isFilter}{hasFilter}{editingFilter}{draftFilter}{pendingFilter}</div>; }",
    },
    {
      name: "boolean initializers on filter and *Filter are not flagged",
      filename: "src/app/tickets/page.tsx",
      code: "import { useState } from 'react'; export function TicketsPage() { const [filter] = useState(false); const [activeFilter] = useState(true); const [onlyActiveFilter] = useState<boolean>(false); const [quickFilter] = useState(() => false); const [urgentFilter] = useState(() => { return true; }); const [flaggedFilter] = useState(false as boolean); return <div>{String(filter && activeFilter && onlyActiveFilter && quickFilter && urgentFilter && flaggedFilter)}</div>; }",
    },
    {
      name: "non-static, URL-derived, and object initializers on widened names are not flagged",
      filename: "src/app/prompts/page.tsx",
      code: "import { useSearchParams } from 'next/navigation'; import { useState } from 'react'; export function PromptsPage({ defaultCategory, urlLanguageFilter }: { defaultCategory: string; urlLanguageFilter: string }) { const sp = useSearchParams(); const [languageFilter] = useState(urlLanguageFilter); const [filter] = useState(() => sp.get('filter') ?? 'all'); const [activeCategory] = useState(defaultCategory); const [sortKey] = useState({ dir: 'desc', field: 'updatedAt' }); return <div>{languageFilter}{filter}{activeCategory}{sortKey.field}</div>; }",
    },
    {
      name: "excluded noisy names (query, search, searchQuery, searchTerm, category, range) are not flagged",
      filename: "src/app/support/page.tsx",
      code: "import { useState } from 'react'; export function SupportPage() { const [query] = useState(''); const [search] = useState(''); const [searchQuery] = useState(''); const [searchTerm] = useState(''); const [category] = useState('it'); const [range] = useState('30d'); return <div>{query}{search}{searchQuery}{searchTerm}{category}{range}</div>; }",
    },
    {
      name: "non-route component without URL search hook is not flagged for widened names",
      filename: "src/components/screens/transfers-screen.tsx",
      code: "import { useState } from 'react'; export function TransfersScreen() { const [filter] = useState('all'); const [activeFilter] = useState('domestic'); const [activeCategory] = useState<string | null>(null); const [sortKey] = useState('name'); const [viewMode] = useState('list'); return <div>{filter}{activeFilter}{activeCategory}{sortKey}{viewMode}</div>; }",
    },
    {
      name: "UI library file remains exempt even when calling useSearchParams",
      filename: "src/components/ui/filter-bar.tsx",
      code: "import { useSearchParams } from 'next/navigation'; import { useState } from 'react'; export function FilterBar() { const sp = useSearchParams(); const [filter] = useState('all'); return <div data-o={sp.get('o')}>{filter}</div>; }",
    },
    {
      name: "per-list-item component using widened names is not flagged",
      filename: "src/app/accounts/page.tsx",
      code: "import { useState } from 'react'; export function AccountsPage({ items }: { items: { id: string }[] }) { return <ul>{items.map((item) => <Row key={item.id} />)}</ul>; } function Row() { const [filter] = useState('all'); const [categoryFilter] = useState<string | null>(null); const [activeCategory] = useState<string | null>(null); const [viewMode] = useState('compact'); const [sortKey] = useState('date'); return <li>{filter}{categoryFilter}{activeCategory}{viewMode}{sortKey}</li>; }",
    },
    {
      name: "non-route file with local/type-only/commented useSearchParams or local useSearch is not flagged",
      filename: "src/components/monitor/call-inspector.tsx",
      code: "import type { useSearchParams as NextParams } from 'next/navigation'; import { useState } from 'react'; import { useSearchParams } from './local-params'; function useSearch() { return { tab: 'all' }; } export function CallInspector({ h }: { h?: typeof NextParams }) { const label = 'useSearchParams'; const p = useSearchParams(); const s = useSearch(); const [filter] = useState('all'); return <div data-h={Boolean(h)} data-l={label}>{p.get('o')}{s.tab}{filter}</div>; }",
    },
    {
      name: "lazy and local-const null/undefined initializers on page and currentPage are not flagged",
      filename: "src/components/views/records-view.tsx",
      code: "import { useState } from 'react'; const EMPTY = null; export function RecordsView() { const [page] = useState<RecordsPage | null>(() => null); const [currentPage] = useState(() => undefined); return <div>{String(page)}{String(currentPage)}<Inner /></div>; } function Inner() { const [page] = useState(() => { return null as RecordsPage | null; }); const [currentPage] = useState(EMPTY); return <div>{String(page)}{String(currentPage)}</div>; }",
    },
    {
      name: "explicit boolean type arguments and negation/Boolean calls on filter and *Filter are not flagged",
      filename: "src/app/tickets/page.tsx",
      code: "import { useState } from 'react'; const FLAG = false; export function TicketsPage() { const [filter] = useState<boolean>(); const [activeFilter] = useState<boolean | undefined>(undefined); const [statusFilter] = useState<boolean | null>(null); const [quickFilter] = useState(FLAG); const [urgentFilter] = useState(!true); const [flaggedFilter] = useState(Boolean(false)); return <div>{String(filter)}{String(activeFilter)}{String(statusFilter)}{String(quickFilter)}{String(urgentFilter)}{String(flaggedFilter)}</div>; }",
    },
    {
      name: "custom non-react or locally shadowed useState is not flagged",
      filename: "src/app/tickets/page.tsx",
      code: "import { useState } from '@/lib/url-state'; export function TicketsPage() { const [filter] = useState('all'); return <div>{filter}<Local /></div>; } function Local() { function useState(v: string) { return [v] as const; } const [activeTab] = useState('overview'); return <div>{activeTab}</div>; }",
    },
    {
      name: "non-static local const initializer stays silent",
      filename: "src/app/prompts/page.tsx",
      code: "import { useState } from 'react'; export function PromptsPage({ urlLanguageFilter }: { urlLanguageFilter: string }) { const initial = urlLanguageFilter; const [languageFilter] = useState(initial); return <div>{languageFilter}</div>; }",
    },
    {
      name: "destructuring boolean default on filter stays silent",
      filename: "src/app/tickets/page.tsx",
      code: "import { useState } from 'react'; export function TicketsPage() { const [filter = false] = useState<boolean>(); const [activeFilter = true] = useState(); return <div>{String(filter)}{String(activeFilter)}</div>; }",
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
    {
      name: "bare filter initialized to string, null, or undefined is flagged in route files",
      filename: "src/app/integrations/page.tsx",
      code: "import { useState } from 'react'; export function IntegrationsPage() { const [filter] = useState('all'); return <div>{filter}<Panel /></div>; } function Panel() { const [filter] = useState<string | null>(null); return <div>{filter}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
    {
      name: "guarded *Filter suffix names are flagged in route files",
      filename: "src/app/requests/page.tsx",
      code: "import { useState } from 'react'; export function RequestsPage() { const [activeFilter] = useState('all'); const [categoryFilter] = useState<string | null>(null); const [agentFilter] = useState('all'); const [channelFilter] = useState('all'); const [callFilter] = useState(''); const [classFilter] = useState<null | string>(null); const [methodFilter] = useState('all'); return <div>{activeFilter}{categoryFilter}{agentFilter}{channelFilter}{callFilter}{classFilter}{methodFilter}</div>; }",
      errors: [
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
      ],
    },
    {
      name: "activeCategory and selectedCategory are flagged in route files",
      filename: "src/app/knowledge/page.tsx",
      code: "import { useState } from 'react'; export function KnowledgePage() { const [activeCategory] = useState<string | null>(null); const [selectedCategory] = useState('policies'); return <div>{activeCategory}{selectedCategory}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
    {
      name: "widened sort, range, and view-mode names are flagged in route files",
      filename: "src/app/analytics/page.tsx",
      code: "import { useState } from 'react'; export function AnalyticsPage() { const [sortKey] = useState('date'); const [sortField] = useState('created'); const [sortCol] = useState('priority'); const [sortColumn] = useState('updated'); const [dateRange] = useState('30d'); const [timeRange] = useState('24h'); const [viewMode] = useState('table'); const [activeView] = useState('overview'); const [selectedView] = useState('summary'); return <div>{sortKey}{sortField}{sortCol}{sortColumn}{dateRange}{timeRange}{viewMode}{activeView}{selectedView}</div>; }",
      errors: [
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
      ],
    },
    {
      name: "non-route file calling next/navigation useSearchParams flags sibling component view state",
      filename: "src/components/monitor/call-monitor.tsx",
      code: "import { useSearchParams } from 'next/navigation'; import { useState } from 'react'; export function CallMonitor() { const p = useSearchParams(); return <Results q={p.toString()} />; } function Results({ q }: { q: string }) { const [page] = useState(0); const [classFilter] = useState<string | null>(null); return <div>{q}{page}{classFilter}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
    {
      name: "non-route file calling @tanstack/react-router useSearch flags view state",
      filename: "src/components/monitor/incident-monitor.tsx",
      code: "import { useSearch } from '@tanstack/react-router'; import { useState } from 'react'; export function IncidentMonitor() { const s = useSearch({ strict: false }); const [sortKey] = useState('createdAt'); const [dateRange] = useState('30d'); return <div data-s={String(s)}>{sortKey}{dateRange}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
    {
      name: "non-route file calling aliased react-router-dom useSearchParams with lazy and namespace useState",
      filename: "src/components/drawer/audit-drawer.tsx",
      code: "import * as React from 'react'; import { useState } from 'react'; import { useSearchParams as useRouterParams } from 'react-router-dom'; export function AuditDrawer() { const [p] = useRouterParams(); const [filter] = useState(() => 'all' as const); const [categoryFilter] = React.useState(() => { return null as string | null; }); const [viewMode] = React['useState'](() => `compact`); return <div data-t={p.get('t')}>{filter}{categoryFilter}{viewMode}</div>; }",
      errors: [
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
      ],
    },
    {
      name: "null or undefined filter/categoryFilter synced via useEffect is still flagged",
      filename: "src/app/networks/page.tsx",
      code: "import { useRouter, useSearchParams } from 'next/navigation'; import { useEffect, useState } from 'react'; export function NetworksPage() { const router = useRouter(); const sp = useSearchParams(); const [filter] = useState<string | null>(null); const [categoryFilter] = useState<string | undefined>(undefined); useEffect(() => { router.replace(`?${sp.toString()}`); }, [filter, categoryFilter, router, sp]); return <div>{filter}{categoryFilter}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
    {
      name: "camelCase boundary allows issueFilter, issuerFilter, hashtagFilter, and showroomFilter",
      filename: "src/app/issues/page.tsx",
      code: "import { useState } from 'react'; export function IssuesPage() { const [issueFilter] = useState('open'); const [issuerFilter] = useState('all'); const [hashtagFilter] = useState('news'); const [showroomFilter] = useState('main'); return <div>{issueFilter}{issuerFilter}{hashtagFilter}{showroomFilter}</div>; }",
      errors: [
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
        { messageId: "preferUrlSearchParams" },
      ],
    },
    {
      name: "aliased useState import from react is flagged",
      filename: "src/app/issues/page.tsx",
      code: "import { useState as useViewState } from 'react'; export function IssuesPage() { const [filter] = useViewState('all'); return <div>{filter}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }],
    },
    {
      name: "same-file static const initializer is flagged",
      filename: "src/components/calls/call-log-view.tsx",
      code: "import { useState } from 'react'; const ALL = 'all'; export function CallLogView() { const [useCaseFilter] = useState(ALL); const [outcomeFilter] = useState(ALL); return <div>{useCaseFilter}{outcomeFilter}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }, { messageId: "preferUrlSearchParams" }],
    },
    {
      name: "TanStack Router getRouteApi and createFileRoute useSearch unlock non-route files",
      filename: "src/components/monitor/route-api-monitor.tsx",
      code: "import { getRouteApi } from '@tanstack/react-router'; import { useState } from 'react'; const routeApi = getRouteApi('/incidents'); export function IncidentMonitor() { const s = routeApi.useSearch(); const [sortKey] = useState('createdAt'); return <div data-s={String(s)}>{sortKey}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }],
    },
    {
      name: "TanStack Router createFileRoute(...)(...).useSearch unlocks non-route files",
      filename: "src/components/monitor/file-route-monitor.tsx",
      code: "import { createFileRoute } from '@tanstack/react-router'; import { useState } from 'react'; export const Route = createFileRoute('/incidents')({ component: IncidentMonitor }); function IncidentMonitor() { const s = Route.useSearch(); const [dateRange] = useState('30d'); return <div data-s={String(s)}>{dateRange}</div>; }",
      errors: [{ messageId: "preferUrlSearchParams" }],
    },
    {
      name: "destructuring default AssignmentPattern reports on the state identifier",
      filename: "src/app/tickets/page.tsx",
      code: "import { useState } from 'react'; export function TicketsPage() { const [filter = 'all', setFilter] = useState<string>(); return <button type='button' onClick={() => setFilter('open')}>{filter}</button>; }",
      errors: [{ messageId: "preferUrlSearchParams" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-url-search-params-for-view-state"])).resolves.toBeGreaterThan(0);
});
