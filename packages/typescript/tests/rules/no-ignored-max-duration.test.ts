import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll } from "vitest";

import rule from "../../src/rules/no-ignored-max-duration.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "max-duration-"));
afterAll(() => rmSync(TEMP, { recursive: true, force: true }));

function project(name: string, manifest: string): string {
  const directory = join(TEMP, name);
  mkdirSync(directory);
  writeFileSync(join(directory, "package.json"), manifest);
  return directory;
}

const WORKER_APP = project("worker-app", '{ "dependencies": { "@opennextjs/cloudflare": "1.21.2", "next": "16.0.0" } }');
const OTHER_HOST = project("other-host", '{ "dependencies": { "next": "16.0.0" } }');
const ROUTE = join(WORKER_APP, "src/app/api/chat/route.ts");
const LIMIT = "export const maxDuration = 60;\n";

const silent = (name: string, code: string, filename = ROUTE) => ({ name, code, filename });
const ignored = (name: string, code: string, filename = ROUTE) => ({ name, code, filename, errors: [{ messageId: "ignoredLimit" }] });

ruleTester().run("no-ignored-max-duration", rule, {
  valid: [
    silent("app on another host", LIMIT, join(OTHER_HOST, "src/app/api/chat/route.ts")),
    silent("limit on the call", 'export const POST = () => fetch("https://example.com", { signal: AbortSignal.timeout(60_000) });'),
    silent("constant that is not exported", "const maxDuration = 60;"),
    silent("other segment config", 'export const dynamic = "force-dynamic";'),
    silent("export of a namespace", "export namespace Call { export const maxDuration = 60; }"),
    silent("module that is not a segment file", LIMIT, join(WORKER_APP, "src/app/api/chat/limits.ts")),
    silent("file whose name only ends in route", LIMIT, join(WORKER_APP, "src/app/api/chat/my-route.ts")),
    silent("route file outside the app folder", LIMIT, join(WORKER_APP, "src/lib/route.ts")),
    silent("private folder", LIMIT, join(WORKER_APP, "src/app/_lib/route.ts")),
  ],
  invalid: [
    ignored("route handler", LIMIT),
    ignored("page, whose limit covers its server actions", LIMIT, join(WORKER_APP, "app/orders/page.tsx")),
    ignored("layout at the top of app", LIMIT, join(WORKER_APP, "app/layout.jsx")),
    ignored("route group and dynamic folder", LIMIT, join(WORKER_APP, "app/(shop)/[id]/route.js")),
    ignored("beside other config", 'export const runtime = "nodejs", maxDuration = 60;'),
    ignored("typed value", "export const maxDuration: number = 60;"),
  ],
});
