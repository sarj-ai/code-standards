import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll } from "vitest";

import rule from "../../src/rules/no-redundant-route-handler-config.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "route-handler-config-"));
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
const DYNAMIC = 'export const dynamic = "force-dynamic";\n';
const GET = "export async function GET() { return new Response(); }\n";
const POST = "export async function POST() { return new Response(); }\n";

const silent = (name: string, code: string, filename = ROUTE) => ({ name, code, filename });
const runtime = (name: string, code: string, output: string | null, filename = ROUTE) => ({ name, code, filename, output, errors: [{ messageId: "runtime" }] });
const dynamic = (name: string, code: string, output: string | null) => ({
  name, code, filename: ROUTE, output: null,
  errors: [{ messageId: "dynamic", ...(output !== null && { suggestions: [{ messageId: "removeDynamic", output }] }) }],
});

ruleTester().run("no-redundant-route-handler-config", rule, {
  valid: [
    silent("edge runtime", `export const runtime = "edge";\n${GET}`),
    silent("runtime that is not exported", `const runtime = "nodejs";\n${GET}`),
    silent("runtime known only at run time", `export const runtime = process.env.RUNTIME;\n${GET}`),
    silent("runtime that can change", `export let runtime = "nodejs";\n${GET}`),
    silent("another export with the same value", `export const engine = "nodejs";\n${GET}`),
    silent("page, which can override its layout", RUNTIME, join(NEXT_APP, "src/app/orders/page.tsx")),
    silent("file whose name only ends in route", RUNTIME, join(NEXT_APP, "src/app/api/orders/my-route.ts")),
    silent("route file outside the app folder", RUNTIME, join(NEXT_APP, "src/lib/route.ts")),
    silent("package without Next.js", RUNTIME, join(OTHER_APP, "src/app/api/orders/route.ts")),
    silent("other dynamic value", `export const dynamic = "force-static";\n${POST}`),
    silent("GET function", DYNAMIC + GET),
    silent("GET constant", `${DYNAMIC}export const GET = () => new Response();`),
    silent("GET among the constants of a pattern", `${DYNAMIC}import { handlers } from "./auth"; export const { GET, POST } = handlers;`),
    silent("GET renamed in a pattern", `${DYNAMIC}import { handlers } from "./auth"; export const { read: GET } = handlers;`),
    silent("rest of a pattern", `${DYNAMIC}import { handlers } from "./auth"; export const { POST, ...others } = handlers;`),
    silent("GET in an export list", `${DYNAMIC}const handler = () => new Response(); export { handler as GET, handler as POST };`),
    silent("GET from another module", `${DYNAMIC}export { GET } from "./handlers";`),
    silent("unknown exports of another module", `${DYNAMIC}export * from "./handlers";`),
    silent("fetch with its own lifetime", `${DYNAMIC}export const POST = () => fetch("https://example.com", { next: { revalidate: false } });`),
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
    dynamic("only POST", DYNAMIC + POST, POST),
    dynamic("only POST in a pattern", `${DYNAMIC}import { handlers } from "./auth"; export const { POST } = handlers;`, 'import { handlers } from "./auth"; export const { POST } = handlers;'),
    dynamic("only POST in an export list", `${DYNAMIC}export { POST } from "./handlers";`, 'export { POST } from "./handlers";'),
    dynamic("GET that is not exported", `${DYNAMIC}function GET() {}\n${POST}`, `function GET() {}\n${POST}`),
    dynamic("revalidatePath is not a fetch option", `${DYNAMIC}import { revalidatePath } from "next/cache";\n${POST}`, `import { revalidatePath } from "next/cache";\n${POST}`),
    dynamic("comment above", `// Never cache\n${DYNAMIC}${POST}`, null),
    { name: "both settings", code: RUNTIME + DYNAMIC + POST, filename: ROUTE, output: DYNAMIC + POST, errors: [{ messageId: "runtime" }, { messageId: "dynamic", suggestions: [{ messageId: "removeDynamic", output: RUNTIME + POST }] }] },
  ],
});
