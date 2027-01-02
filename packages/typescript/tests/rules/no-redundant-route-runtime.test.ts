import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll } from "vitest";

import rule from "../../src/rules/no-redundant-route-runtime.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "route-runtime-"));
afterAll(() => rmSync(TEMP, { recursive: true, force: true }));

function project(name: string, manifest: string, files: Readonly<Record<string, string>> = {}): string {
  const directory = join(TEMP, name);
  mkdirSync(directory, { recursive: true });
  writeFileSync(join(directory, "package.json"), manifest);
  for (const [relativePath, content] of Object.entries(files)) {
    const target = join(directory, relativePath);
    mkdirSync(join(target, ".."), { recursive: true });
    writeFileSync(target, content);
  }
  return directory;
}

const NEXT_APP = project("next-app", '{ "dependencies": { "next": "16.0.0" } }', {
  "src/app/layout.tsx": "export default function RootLayout({ children }: { children: unknown }) { return children; }\n",
  "src/app/edge/layout.tsx": 'export const runtime = "edge";\nexport default function EdgeLayout({ children }: { children: unknown }) { return children; }\n',
  "src/app/cond-edge/layout.tsx": 'export const runtime = "nodejs" === process.env.RUNTIME ? "nodejs" : "edge";\nexport default function CondLayout({ children }: { children: unknown }) { return children; }\n',
  "src/app/multi-decl/layout.tsx": 'export const metadata = { title: "Edge" }, runtime = "edge";\nexport default function MultiDeclLayout({ children }: { children: unknown }) { return children; }\n',
  "src/app/destructured-edge/layout.tsx": 'export const { runtime } = { runtime: "edge" as const };\nexport default function DestructuredLayout({ children }: { children: unknown }) { return children; }\n',
  "src/app/commented-edge/layout.tsx": 'export /* edge */ const runtime = "edge";\nexport default function CommentedEdgeLayout({ children }: { children: unknown }) { return children; }\n',
  "src/app/dynamic-rt/layout.tsx": "export const runtime = process.env.RUNTIME;\nexport default function DynamicLayout({ children }: { children: unknown }) { return children; }\n",
  "src/app/reexport-rt/layout.tsx": 'const runtime = "edge";\nexport { runtime };\nexport default function ReexportLayout({ children }: { children: unknown }) { return children; }\n',
  "src/app/node-only/layout.tsx": 'export const runtime = "nodejs";\nexport default function NodeLayout({ children }: { children: unknown }) { return children; }\n',
  "src/app/node-union-type/layout.tsx": 'export const runtime: "nodejs" | "edge" = /* default */ "nodejs";\nexport default function NodeUnionLayout({ children }: { children: unknown }) { return children; }\n',
  "src/app/comment-only/layout.tsx": '// export const runtime = "edge";\nexport const title = "Node runtime dashboard"\nexport default function CommentOnlyLayout({ children }: { children: unknown }) { return children }\n',
  "src/app/aliased-reexport/layout.tsx": 'export { runtime as appRuntime, type runtime } from "./config";\nexport default function AliasedLayout({ children }: { children: unknown }) { return children; }\n',
  "src/app/js-jsx/layout.js": 'export default function JsLayout({ children }) { return <div data-runtime="node">{children}</div>; }\n',
  "src/app/paren-node/layout.tsx": 'export const runtime = ("nodejs");\nexport default function ParenNodeLayout({ children }: { children: unknown }) { return children; }\n',
});
const SHARED_EDGE_LAYOUT = join(TEMP, "shared-edge-layout.tsx");
writeFileSync(SHARED_EDGE_LAYOUT, 'export const runtime = "edge";\nexport default function SharedEdgeLayout({ children }: { children: unknown }) { return children; }\n');
mkdirSync(join(NEXT_APP, "src/app/symlink-edge"), { recursive: true });
symlinkSync(SHARED_EDGE_LAYOUT, join(NEXT_APP, "src/app/symlink-edge/layout.tsx"));

const SYMLINK_MANIFEST = join(TEMP, "shared-next-package.json");
writeFileSync(SYMLINK_MANIFEST, '{ "dependencies": { "next": "16.0.0" } }');
const SYMLINK_APP = join(TEMP, "symlink-app");
mkdirSync(join(SYMLINK_APP, "app/orders"), { recursive: true });
symlinkSync(SYMLINK_MANIFEST, join(SYMLINK_APP, "package.json"));

const HOISTED_MONOREPO = project("hoisted-monorepo", '{ "dependencies": { "next": "16.0.0" } }', {
  "apps/app/next.config.ts": "export default {};\n",
  "apps/pages/next.config.ts": "export default {};\n",
});

const OTHER_APP = project("other-app", '{ "dependencies": { "hono": "4.0.0" } }');
const ROUTE = join(NEXT_APP, "src/app/api/orders/route.ts");

const RUNTIME = 'export const runtime = "nodejs";\n';
const GET = "export async function GET() { return new Response(); }\n";
const PAGE = "export default function OrdersPage() { return null; }\n";
const LAYOUT = "export default function SectionLayout({ children }: { children: unknown }) { return children; }\n";

const silent = (name: string, code: string, filename = ROUTE) => ({ name, code, filename });
const runtime = (name: string, code: string, output: string | null, filename = ROUTE) => ({ name, code, filename, output, errors: [{ messageId: "redundantRuntime" }] });

ruleTester().run("no-redundant-route-runtime", rule, {
  valid: [
    silent("edge runtime", `export const runtime = "edge";\n${GET}`),
    silent("runtime that is not exported", `const runtime = "nodejs";\n${GET}`),
    silent("runtime known only at run time", `export const runtime = process.env.RUNTIME;\n${GET}`),
    silent("runtime that can change", `export let runtime = "nodejs";\n${GET}`),
    silent("another export with the same value", `export const engine = "nodejs";\n${GET}`),
    silent("page restoring nodejs under an edge layout", RUNTIME + PAGE, join(NEXT_APP, "src/app/edge/page.tsx")),
    silent("nested page restoring nodejs under an ancestor edge layout", RUNTIME + PAGE, join(NEXT_APP, "src/app/edge/nested/page.tsx")),
    silent("nested layout restoring nodejs under an ancestor edge layout", RUNTIME + LAYOUT, join(NEXT_APP, "src/app/edge/nested/layout.tsx")),
    silent("default fallback restoring nodejs under an edge layout", RUNTIME + PAGE, join(NEXT_APP, "src/app/edge/@modal/default.tsx")),
    silent("page under layout with conditional runtime starting with nodejs", RUNTIME + PAGE, join(NEXT_APP, "src/app/cond-edge/page.tsx")),
    silent("page under layout with multi-declarator edge runtime", RUNTIME + PAGE, join(NEXT_APP, "src/app/multi-decl/page.tsx")),
    silent("page under layout with destructured edge runtime", RUNTIME + PAGE, join(NEXT_APP, "src/app/destructured-edge/page.tsx")),
    silent("page under layout with inline comment before const runtime", RUNTIME + PAGE, join(NEXT_APP, "src/app/commented-edge/page.tsx")),
    silent("page under symlinked edge layout", RUNTIME + PAGE, join(NEXT_APP, "src/app/symlink-edge/page.tsx")),
    silent("page under layout with dynamic runtime", RUNTIME + PAGE, join(NEXT_APP, "src/app/dynamic-rt/page.tsx")),
    silent("page under layout that re-exports runtime", RUNTIME + PAGE, join(NEXT_APP, "src/app/reexport-rt/page.tsx")),
    silent("file whose name only ends in route", RUNTIME, join(NEXT_APP, "src/app/api/orders/my-route.ts")),
    silent("route file outside the app folder", RUNTIME, join(NEXT_APP, "src/lib/route.ts")),
    silent("non-router components/app folder inside a Next package", RUNTIME + LAYOUT, join(NEXT_APP, "src/components/app/layout.tsx")),
    silent("test fixture under tests/fixtures/app", RUNTIME + PAGE, join(NEXT_APP, "tests/fixtures/app/page.tsx")),
    silent("Pages Router path containing an app folder", RUNTIME + GET, join(NEXT_APP, "src/pages/app/route.ts")),
    silent("Pages Router page under pages/app", RUNTIME + PAGE, join(NEXT_APP, "pages/app/page.tsx")),
    silent("Pages Router file inside hoisted workspace named app", RUNTIME + PAGE, join(HOISTED_MONOREPO, "apps/app/src/pages/app/page.tsx")),
    silent("private folder", RUNTIME, join(NEXT_APP, "src/app/_lib/route.ts")),
    silent("nested app folder under private folder", RUNTIME + PAGE, join(NEXT_APP, "src/app/_lib/app/page.tsx")),
    silent("export of a namespace", `namespace Edge { export const runtime = "nodejs"; }\nexport const GET = () => new Response(Edge.runtime);`),
    silent("package without Next.js", RUNTIME, join(OTHER_APP, "src/app/api/orders/route.ts")),
  ],
  invalid: [
    runtime("default runtime", RUNTIME + GET, GET),
    runtime("default runtime in a JavaScript route at the top of app", RUNTIME + GET, GET, join(NEXT_APP, "app/route.js")),
    runtime("route handler under an edge layout does not inherit layout runtime", RUNTIME + GET, GET, join(NEXT_APP, "src/app/edge/api/route.ts")),
    runtime("default runtime in a page with no edge ancestor", RUNTIME + PAGE, PAGE, join(NEXT_APP, "src/app/orders/page.tsx")),
    runtime("default runtime in a layout with no edge ancestor", RUNTIME + LAYOUT, LAYOUT, join(NEXT_APP, "src/app/orders/layout.tsx")),
    runtime("default runtime in root layout", RUNTIME + LAYOUT, LAYOUT, join(NEXT_APP, "src/app/layout.tsx")),
    runtime("default runtime in a page under a nodejs-only layout", RUNTIME + PAGE, PAGE, join(NEXT_APP, "src/app/node-only/page.tsx")),
    runtime("default runtime in a page under a typed and commented nodejs layout", RUNTIME + PAGE, PAGE, join(NEXT_APP, "src/app/node-union-type/page.tsx")),
    runtime("default runtime in a page under a layout mentioning runtime only in comments and strings", RUNTIME + PAGE, PAGE, join(NEXT_APP, "src/app/comment-only/page.tsx")),
    runtime("default runtime in a page under a layout with aliased or type-only runtime export", RUNTIME + PAGE, PAGE, join(NEXT_APP, "src/app/aliased-reexport/page.tsx")),
    runtime("default runtime in a page under a .js JSX layout mentioning runtime", RUNTIME + PAGE, PAGE, join(NEXT_APP, "src/app/js-jsx/page.js")),
    runtime("default runtime in a page under a layout with parenthesized nodejs runtime", RUNTIME + PAGE, PAGE, join(NEXT_APP, "src/app/paren-node/page.tsx")),
    runtime("default runtime in a package with a symlinked package.json", RUNTIME + PAGE, PAGE, join(SYMLINK_APP, "app/orders/page.tsx")),
    runtime("default runtime in hoisted workspace named pages", RUNTIME + PAGE, PAGE, join(HOISTED_MONOREPO, "apps/pages/src/app/orders/page.tsx")),
    runtime("default runtime in hoisted workspace named app", RUNTIME + LAYOUT, LAYOUT, join(HOISTED_MONOREPO, "apps/app/src/app/layout.tsx")),
    runtime("default runtime in a default slot fallback", RUNTIME + PAGE, PAGE, join(NEXT_APP, "src/app/@modal/default.tsx")),
    runtime("default runtime in an App Router segment named pages", RUNTIME + PAGE, PAGE, join(NEXT_APP, "src/app/pages/page.tsx")),
    runtime("asserted value", `export const runtime = "nodejs" as const;\n${GET}`, GET),
    runtime("Windows line ends", `import "server-only";\r\nexport const runtime = "nodejs";\r\n${GET}`, `import "server-only";\r\n${GET}`),
    runtime("last line without a line end", `${GET}export const runtime = "nodejs"`, GET),
    runtime("comment of an earlier block", `// Orders API\n\n${RUNTIME}${GET}`, `// Orders API\n\n${GET}`),
    runtime("comment above", `// Needs node:crypto\n${RUNTIME}${GET}`, null),
    runtime("comment behind", `export const runtime = "nodejs"; // Needs node:crypto\n${GET}`, null),
    runtime("comment inside", `export const runtime = /* default */ "nodejs";\n${GET}`, null),
    runtime("second variable", `export const runtime = "nodejs", maxDuration = 60;\n${GET}`, null),
    runtime("other code on the line", `import "server-only"; ${RUNTIME}${GET}`, null),
    runtime("runtime that the file reads", `${RUNTIME}export const GET = () => new Response(runtime);`, null),
    runtime("no semicolon before a line that would join it", `const a = handler\n${RUNTIME}(globalThis as any).x = 1;\n`, null),
    runtime("semicolon before such a line", `const a = handler;\n${RUNTIME}[a].forEach(run);\n`, "const a = handler;\n[a].forEach(run);\n"),
    runtime("such a line at the top", `${RUNTIME}(globalThis as any).x = 1;\n`, "(globalThis as any).x = 1;\n"),
  ],
});
