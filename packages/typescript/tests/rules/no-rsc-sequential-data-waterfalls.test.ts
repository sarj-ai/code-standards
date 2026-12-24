import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-rsc-sequential-data-waterfalls.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-rsc-sequential-data-waterfalls", rule, {
  valid: [
    {
      name: "parallel Promise.all in page.tsx",
      filename: "src/app/calls/page.tsx",
      code: "export default async function Page() { const [a, b] = await Promise.all([getA(), getB()]); return <div>{a}{b}</div>; }",
    },
    {
      name: "dependent sequential awaits",
      filename: "src/app/calls/page.tsx",
      code: "export default async function Page() { const svcs = await Services.forRequest(); const me = await svcs.user.me(); return <div>{me.id}</div>; }",
    },
    {
      name: "dependent destructured await",
      filename: "src/app/calls/page.tsx",
      code: "export default async function Page({ params }: { params: Promise<{ id: string }> }) { const { id } = await params; const item = await getItem(id); return <div>{item.name}</div>; }",
    },
    {
      name: "guard followed by read is exempt",
      filename: "src/app/calls/page.tsx",
      code: "export default async function Page() { const session = await requireSession(); const items = await listItems(); return <div>{items.length}</div>; }",
    },
    {
      name: "use client file is skipped",
      filename: "src/app/calls/widget.tsx",
      code: "'use client';\nexport async function helper() { const a = await getA(); const b = await getB(); return [a, b]; }",
    },
    {
      name: "POST route handler is skipped for sequential side-effect ordering",
      filename: "src/app/api/items/route.ts",
      code: "export async function POST() { const a = await getA(); const b = await getB(); return Response.json({ a, b }); }",
    },
    {
      name: "GET route handler using Promise.all inside try block",
      filename: "src/app/api/items/[id]/route.ts",
      code: "export async function GET(_req: Request, { params }: { params: Promise<{ id: string }> }) { try { const [{ id }, svcs] = await Promise.all([params, Services.forRequest()]); return Response.json(await svcs.get(id)); } catch { return Response.json({}, { status: 500 }); } }",
    },
    {
      name: "use server file is skipped",
      filename: "src/app/calls/actions.ts",
      code: "'use server';\nexport async function loader() { const a = await getA(); const b = await getB(); return [a, b]; }",
    },
    {
      name: "dependent await through pure intermediate const binding is allowed",
      filename: "src/app/batch-calls/create/page.tsx",
      code: "export default async function Page({ searchParams }: { searchParams: Promise<{ id?: string }> }) { const { id } = await searchParams; const scenarioId = typeof id === 'string' && id.length > 0 ? id : null; const scenario = await getScenario(scenarioId); return <div>{scenario.name}</div>; }",
    },
    {
      name: "request value already held by Next.js followed by one read",
      filename: "src/app/calls/page.tsx",
      code: "export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string>> }) { const sp = await searchParams; const pageSize = await getSavedPageSize(); return <div>{sp.q}{pageSize}</div>; }",
    },
    {
      name: "route params followed by one read in GET handler",
      filename: "src/app/api/items/[id]/route.ts",
      code: "export async function GET(_req: Request, { params }: { params: Promise<{ id: string }> }) { try { const { id } = await params; const svcs = await Services.forRequest(); return Response.json(await svcs.get(id)); } catch { return Response.json({}, { status: 500 }); } }",
    },
    {
      name: "headers, props.params and cookies around one read",
      filename: "src/app/calls/[id]/page.tsx",
      code: "export default async function Page(props: { params: Promise<{ id: string }> }) { const h = await headers(); const { id } = await props.params; const item = await getItem(id); const jar = await cookies(); return <div>{h.get('x')}{item.name}{jar.size}</div>; }",
    },
    {
      name: "params taken from an earlier read keep the dependency",
      filename: "src/app/calls/page.tsx",
      code: "export default async function Page() { const link = await getLink(); const { id } = await link.params; const item = await getItem(id); return <div>{item.name}</div>; }",
    },
  ],
  invalid: [
    {
      name: "two independent reads after an instant request value",
      filename: "src/app/calls/page.tsx",
      code: "export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string>> }) { const sp = await searchParams; const calls = await listCalls(sp.q); const agents = await listAgents(); return <div>{calls.length}{agents.length}</div>; }",
      errors: [{ messageId: "sequentialWaterfall", column: 190 }],
    },
    {
      name: "two independent reads with an instant request value between them",
      filename: "src/app/calls/page.tsx",
      code: "export default async function Page() { const calls = await listCalls(); const jar = await cookies(); const agents = await listAgents(jar.get('org')?.value); return <div>{calls.length}{agents.length}</div>; }",
      errors: [{ messageId: "sequentialWaterfall" }],
    },
    {
      name: "independent awaits in GET route handler inside try block",
      filename: "src/app/api/items/route.ts",
      code: "export async function GET() { try { const items = await listItems(); const totals = await getTotals(); return Response.json({ items, totals }); } catch { return Response.json({}, { status: 500 }); } }",
      errors: [{ messageId: "sequentialWaterfall" }],
    },
    {
      name: "three independent awaits reported once per run",
      filename: "src/app/scenarios/page.tsx",
      code: "export default async function Page() { const a = await getA(); const b = await getB(); const c = await getC(); return <div>{a}{b}{c}</div>; }",
      errors: [{ messageId: "sequentialWaterfall" }],
    },
    {
      name: "independent awaits in TanStack Router loader",
      filename: "src/routes/dashboard.ts",
      code: "export const Route = createRoute({ loader: async ({ context }) => { const a = await context.queryClient.fetchQuery(q1); const b = await context.queryClient.fetchQuery(q2); return { a, b }; } });",
      errors: [{ messageId: "sequentialWaterfall" }],
    },
    {
      name: "independent awaits inside try block in page.tsx",
      filename: "src/app/dashboard/page.tsx",
      code: "export default async function Page() { try { const a = await getA(); const b = await getB(); return <div>{a}{b}</div>; } catch { return null; } }",
      errors: [{ messageId: "sequentialWaterfall" }],
    },
    {
      name: "independent awaits inside if branch in page.tsx",
      filename: "src/app/dashboard/page.tsx",
      code: "export default async function Page({ show }: { show: boolean }) { if (show) { const a = await getA(); const b = await getB(); return <div>{a}{b}</div>; } return null; }",
      errors: [{ messageId: "sequentialWaterfall" }],
    },
    {
      name: "independent awaits in async Server Component tsx",
      filename: "src/components/summary-panel.tsx",
      code: "export async function SummaryPanel() { const stats = await getStats(); const alerts = await getAlerts(); return <section>{stats.total}{alerts.length}</section>; }",
      errors: [{ messageId: "sequentialWaterfall" }],
    },
    {
      name: "independent awaits in App Router template.tsx",
      filename: "src/app/dashboard/template.tsx",
      code: "export default async function Template({ children }: { children: React.ReactNode }) { const a = await getA(); const b = await getB(); return <div data-a={a} data-b={b}>{children}</div>; }",
      errors: [{ messageId: "sequentialWaterfall" }],
    },
    {
      name: "independent awaits in App Router parallel route default.tsx",
      filename: "src/app/dashboard/@panel/default.tsx",
      code: "export default async function Default() { const a = await getA(); const b = await getB(); return <div>{a}{b}</div>; }",
      errors: [{ messageId: "sequentialWaterfall" }],
    },
    {
      name: "independent awaits separated by pure synchronous const binding",
      filename: "src/app/batch-calls/create/page.tsx",
      code: "export default async function Page() { const { id } = await getSelection(); const currentId = typeof id === 'string' && id.length > 0 ? id : null; const svcs = await Services.forRequest(); return <div data-id={currentId}>{svcs.name}</div>; }",
      errors: [{ messageId: "sequentialWaterfall" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-rsc-sequential-data-waterfalls"])).resolves.toBeGreaterThan(0);
});
