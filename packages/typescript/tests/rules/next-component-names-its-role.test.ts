import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll, expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/next-component-names-its-role.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const ROOT = mkdtempSync(join(tmpdir(), "sarj-next-component-names-"));
const WEB = join(ROOT, "web");
const VITE = join(ROOT, "vite");
for (const [root, dependencies] of [[WEB, { next: "16.0.0" }], [VITE, { vite: "8.0.0" }]] as const) {
  mkdirSync(root, { recursive: true });
  writeFileSync(join(root, "package.json"), JSON.stringify({ dependencies }));
}
afterAll(() => rmSync(ROOT, { recursive: true, force: true }));

function web(path: string): string {
  return join(WEB, path);
}

function renamed(name: string, suffix: string, file: string): { messageId: string; data: Record<string, string> }[] {
  const role = file.replace(/\.[jt]sx?$/u, "");
  const suggestion = `${name.charAt(0).toUpperCase()}${name.slice(1)}${suffix}`;
  return [{ messageId: "role", data: { file, name, role, suffix, suggestion } }];
}

ruleTester({ lang: "tsx" }).run("next-component-names-its-role", rule, withDefaults({ filename: web("src/app/orders/page.tsx") }, {
  valid: [
    { name: "named page", code: "export default async function OrdersPage() { return null; }" },
    { name: "the role alone", code: "export default function Page() { return null; }" },
    { name: "named through a constant", code: "const OrdersPage = memo(() => null); export default OrdersPage;" },
    { name: "named layout", filename: web("app/layout.tsx"), code: "export default function RootLayout({ children }) { return children; }" },
    { name: "named template", filename: web("app/template.tsx"), code: "export default function Template({ children }) { return children; }" },
    { name: "loading", filename: web("src/app/loading.tsx"), code: "export default function Loading() { return null; }" },
    { name: "error boundary", filename: web("src/app/error.tsx"), code: "export default function OrdersErrorBoundary() { return null; }" },
    { name: "global error", filename: web("src/app/global-error.tsx"), code: "export default function GlobalError() { return null; }" },
    { name: "not found page", filename: web("src/app/not-found.tsx"), code: "export default function NotFoundPage() { return null; }" },
    { name: "forbidden", filename: web("src/app/forbidden.tsx"), code: "export default function Forbidden() { return null; }" },
    { name: "unauthorized", filename: web("src/app/unauthorized.tsx"), code: "export default function UnauthorizedPage() { return null; }" },
    { name: "parallel route default", filename: web("src/app/@modal/default.tsx"), code: "export default function Nothing() { return null; }" },
    { name: "anonymous component", code: "export default function () { return null; }" },
    { name: "wrapped component", code: "function Orders() { return null; } export default withAccess(Orders);" },
    { name: "imported component", code: "import Orders from './orders'; export default Orders;" },
    { name: "re-exported component", code: "export { Orders as default } from './orders';" },
    { name: "re-exported page", code: "export { default, metadata } from '../page';" },
    { name: "only other exports", code: "export function Orders() { return null; }" },
    { name: "component beside the page", filename: web("src/app/orders/orders.tsx"), code: "export default function Orders() { return null; }" },
    { name: "private folder", filename: web("src/app/_parts/page.tsx"), code: "export default function Orders() { return null; }" },
    { name: "Pages Router", filename: web("src/pages/app/page.tsx"), code: "export default function Orders() { return null; }" },
    { name: "app folder outside the route tree", filename: web("src/features/app/page.tsx"), code: "export default function Orders() { return null; }" },
    { name: "package without Next", filename: join(VITE, "src/app/page.tsx"), code: "export default function Orders() { return null; }" },
    { name: "generated file", code: "// @generated\nexport default function Orders() { return null; }" },
  ],
  invalid: [
    { name: "page named like a list", code: "export default async function Orders() { return null; }", errors: renamed("Orders", "Page", "page.tsx") },
    { name: "route group and parameter", filename: web("app/(list)/[orderId]/page.jsx"), code: "export default function OrderDetail() { return null; }", errors: renamed("OrderDetail", "Page", "page.jsx") },
    { name: "create-next-app name", filename: web("app/page.tsx"), code: "export default function Home() { return null; }", errors: renamed("Home", "Page", "page.tsx") },
    { name: "role in the middle", code: "export default function PageOfOrders() { return null; }", errors: renamed("PageOfOrders", "Page", "page.tsx") },
    { name: "lowercase name", code: "export default function orders() { return null; }", errors: renamed("orders", "Page", "page.tsx") },
    { name: "exported by name", code: "function Orders() { return null; }\nexport default Orders;", errors: renamed("Orders", "Page", "page.tsx") },
    { name: "exported as default", code: "const Orders = () => null;\nexport { Orders as default };", errors: renamed("Orders", "Page", "page.tsx") },
    { name: "class component", filename: web("src/app/error.tsx"), code: "export default class Failure extends Component {}", errors: renamed("Failure", "Error", "error.tsx") },
    { name: "layout", filename: web("src/app/layout.tsx"), code: "export default function Shell({ children }) { return children; }", errors: renamed("Shell", "Layout", "layout.tsx") },
    { name: "template", filename: web("src/app/template.tsx"), code: "export default function Shell({ children }) { return children; }", errors: renamed("Shell", "Template", "template.tsx") },
    { name: "loading", filename: web("src/app/loading.tsx"), code: "export default function Skeleton() { return null; }", errors: renamed("Skeleton", "Loading", "loading.tsx") },
    { name: "not found", filename: web("src/app/not-found.tsx"), code: "export default function Missing() { return null; }", errors: renamed("Missing", "NotFound", "not-found.tsx") },
    { name: "suggested name already imported", code: "import { OrdersPage } from './orders-page'; export default function Orders() { return <OrdersPage />; }", errors: [{ messageId: "taken" }] },
    { name: "error showcase page", code: "export default function Error() { return null; }", errors: renamed("Error", "Page", "page.tsx") },
    { name: "hidden built-in", filename: web("src/app/error.tsx"), code: "export default function Error({ reset }) { return null; }", errors: [{ messageId: "shadow" }] },
    { name: "hidden built-in in the global boundary", filename: web("src/app/global-error.tsx"), code: "export default function Error() { return null; }", errors: [{ messageId: "shadow" }] },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["next-component-names-its-role"])).resolves.toBeGreaterThan(0);
});
