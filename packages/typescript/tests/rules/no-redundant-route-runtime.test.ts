import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll } from "vitest";

import rule from "../../src/rules/no-redundant-route-runtime.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "route-runtime-"));
afterAll(() => rmSync(TEMP, { recursive: true, force: true }));

function project(name: string, manifest: string): string {
  const directory = join(TEMP, name);
  mkdirSync(directory);
  writeFileSync(join(directory, "package.json"), manifest);
  return directory;
}

const NEXT_APP = project("next-app", '{ "dependencies": { "next": "16.0.0" } }');
const OTHER_APP = project("other-app", '{ "dependencies": { "hono": "4.0.0" } }');
const ROUTE = join(NEXT_APP, "src/app/api/orders/route.ts");

const RUNTIME = 'export const runtime = "nodejs";\n';
const GET = "export async function GET() { return new Response(); }\n";

const silent = (name: string, code: string, filename = ROUTE) => ({ name, code, filename });
const runtime = (name: string, code: string, output: string | null, filename = ROUTE) => ({ name, code, filename, output, errors: [{ messageId: "redundantRuntime" }] });

ruleTester().run("no-redundant-route-runtime", rule, {
  valid: [
    silent("edge runtime", `export const runtime = "edge";\n${GET}`),
    silent("runtime that is not exported", `const runtime = "nodejs";\n${GET}`),
    silent("runtime known only at run time", `export const runtime = process.env.RUNTIME;\n${GET}`),
    silent("runtime that can change", `export let runtime = "nodejs";\n${GET}`),
    silent("another export with the same value", `export const engine = "nodejs";\n${GET}`),
    silent("page, which can override its layout", RUNTIME, join(NEXT_APP, "src/app/orders/page.tsx")),
    silent("file whose name only ends in route", RUNTIME, join(NEXT_APP, "src/app/api/orders/my-route.ts")),
    silent("route file outside the app folder", RUNTIME, join(NEXT_APP, "src/lib/route.ts")),
    silent("private folder", RUNTIME, join(NEXT_APP, "src/app/_lib/route.ts")),
    silent("export of a namespace", `namespace Edge { export const runtime = "nodejs"; }\nexport const GET = () => new Response(Edge.runtime);`),
    silent("package without Next.js", RUNTIME, join(OTHER_APP, "src/app/api/orders/route.ts")),
  ],
  invalid: [
    runtime("default runtime", RUNTIME + GET, GET),
    runtime("default runtime in a JavaScript route at the top of app", RUNTIME + GET, GET, join(NEXT_APP, "app/route.js")),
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
