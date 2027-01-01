import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { afterAll } from "vitest";

import rule from "../../src/rules/no-single-value-search-params.js";
import { ruleTester } from "./_tester.js";

const TEMP = mkdtempSync(join(tmpdir(), "search-params-"));
afterAll(() => rmSync(TEMP, { recursive: true, force: true }));

function project(name: string, manifest: string): string {
  const directory = join(TEMP, name);
  mkdirSync(directory);
  writeFileSync(join(directory, "package.json"), manifest);
  return directory;
}

const NEXT_APP = project("next-app", '{ "dependencies": { "next": "16.5.3" } }');
const OTHER_APP = project("other-app", '{ "dependencies": { "react": "19.2.0" } }');
const PAGE = join(NEXT_APP, "src/app/(shop)/orders/[id]/page.tsx");

const page = (query: string, declarations = "") =>
  `${declarations}\nexport default function Page({ searchParams }: { searchParams: ${query} }) { return null; }`;
const silent = (name: string, code: string, filename = PAGE) => ({ name, code, filename });
const narrow = (name: string, code: string, names = "`q`", filename = PAGE) =>
  ({ name, code, filename, errors: [{ messageId: "singleValue", data: { names } }] });

ruleTester().run("no-single-value-search-params", rule, {
  valid: [
    silent("string or list", page("Promise<{ q?: string | string[] }>")),
    silent("readonly list", page("Promise<{ q?: string | readonly string[] }>")),
    silent("generic list", page("Promise<{ q?: string | Array<string> }>")),
    silent("record with lists", page("Promise<Record<string, string | string[] | undefined>>")),
    silent("index signature with lists", page("Promise<{ [name: string]: string | string[] | undefined }>")),
    silent("unknown values", page("Promise<{ q?: unknown; r: any }>")),
    silent("never present", page("Promise<{ q?: undefined }>")),
    silent("list behind a local alias", page("Promise<{ q?: Value }>", "type Value = string | string[];")),
    silent("imported value type", page("Promise<{ q?: Status }>", 'import type { Status } from "./status";')),
    silent("imported query type", page("Promise<SearchParams>", 'import type { SearchParams } from "nuqs/server";')),
    silent("imported name that shadows a built-in", page("Promise<Record<string, string>>", 'import type { Record } from "./record";')),
    silent("type parameter of a generic alias", page("Promise<Query<string>>", "type Query<T> = { q?: T };")),
    silent("generated props", 'export default function Page({ searchParams }: PageProps<"/orders">) { return null; }'),
    silent("path parameters", "export default function Page({ params }: { params: Promise<{ id: string }> }) { return null; }"),
    silent("no types", "export default function Page({ searchParams }) { return null; }"),
    silent("no props", "export default function Page() { return null; }"),
    silent("helper in the page file", "function Results({ searchParams }: { searchParams: { q?: string } }) { return null; }\nexport default function Page() { return <Results searchParams={{}} />; }"),
    silent("other export", "export function search({ searchParams }: { searchParams: { q?: string } }) { return null; }"),
    silent("alias that refers to itself", page("Promise<Loop>", "type Loop = Loop | Loop;")),
    silent("list in another part of a union", page("Promise<{ q?: string } | { q?: string[] }>")),
    silent("list in another promise", page("Promise<{ q?: string }> | Promise<{ q?: string[] }>")),
    silent("force-static", `export const dynamic = "force-static";\n${page("Promise<{ q?: string }>")}`),
    silent("app folder inside a private folder", page("Promise<{ q?: string }>"), join(NEXT_APP, "src/app/_lib/app/orders/page.tsx")),
    silent("Pages Router", page("Promise<{ q?: string }>"), join(NEXT_APP, "pages/app/page.tsx")),
    silent("component file", page("Promise<{ q?: string }>"), join(NEXT_APP, "src/app/orders/results.tsx")),
    silent("private folder", page("Promise<{ q?: string }>"), join(NEXT_APP, "src/app/_parts/page.tsx")),
    silent("outside the app folder", page("Promise<{ q?: string }>"), join(NEXT_APP, "src/views/page.tsx")),
    silent("package without Next.js", page("Promise<{ q?: string }>"), join(OTHER_APP, "src/app/page.tsx")),
  ],
  invalid: [
    narrow("optional string", page("Promise<{ q?: string }>")),
    narrow("string or undefined", page("Promise<{ q: string | undefined }>")),
    narrow("literal union", page('Promise<{ q?: "open" | "done" }>')),
    narrow("local alias of a literal union", page("Promise<{ q?: Status }>", 'type Status = "open" | "done";')),
    narrow("number", page("Promise<{ q?: number }>")),
    narrow("quoted name", page('Promise<{ "org_id"?: string }>'), "`org_id`"),
    narrow("synchronous props of Next.js 14", page("{ q?: string }")),
    narrow("only the single values are named", page("Promise<{ a?: string; b?: string | string[]; c?: string }>"), "`a`, `c`"),
    narrow("record", page("Promise<Record<string, string>>"), "every parameter"),
    narrow("record with undefined", page("Promise<Partial<Record<string, string>>>"), "every parameter"),
    narrow("record with fixed keys", page('Promise<Record<"q", string>>'), "some parameters"),
    narrow("computed name", page("Promise<{ [KEY]?: string; r?: string[] }>", 'const KEY = "q";'), "some parameters"),
    narrow("same name in each part of a union", page('Promise<{ q: "a" } | { q: "b" }>')),
    narrow("force-dynamic", `export const dynamic = "force-dynamic";\n${page("Promise<{ q?: string }>")}`),
    narrow("folder named app inside the app folder", page("Promise<{ q?: string }>"), "`q`", join(NEXT_APP, "src/app/app/page.tsx")),
    narrow("index signature", page("Promise<{ [name: string]: string | undefined }>"), "every parameter"),
    narrow("readonly query", page("Promise<Readonly<{ q?: string }>>")),
    narrow("intersection", page("Promise<Base & { q?: string }>", 'import type { Base } from "./base";')),
    narrow("local interface", page("Promise<Query>", "interface Query { q?: string }")),
    narrow("props interface", "interface Props { readonly searchParams: Promise<{ q?: string }> }\nexport default async function Page({ searchParams }: Readonly<Props>) { return null; }"),
    narrow("props in one name", "export default function Page(props: { searchParams: Promise<{ q?: string }> }) { return null; }"),
    narrow("optional props member", "export default function Page({ searchParams }: { searchParams?: Promise<{ q?: string }> }) { return null; }"),
    narrow("arrow function exported by name", "const Page = ({ searchParams }: { searchParams: Promise<{ q?: string }> }) => null;\nexport default Page;"),
    narrow("function exported by name", "function Page({ searchParams }: { searchParams: Promise<{ q?: string }> }) { return null; }\nexport default Page;"),
    narrow("generateMetadata", "export async function generateMetadata({ searchParams }: { searchParams: Promise<{ q?: string }> }) { return {}; }\nexport default function Page() { return null; }"),
    narrow("generateViewport as a constant", "export const generateViewport = ({ searchParams }: { searchParams: Promise<{ q?: string }> }) => ({});\nexport default function Page() { return null; }"),
    narrow("type shared by the page and its metadata", "type Props = { searchParams: Promise<{ q?: string }> };\nexport function generateMetadata({ searchParams }: Props) { return {}; }\nexport default function Page({ searchParams }: Props) { return null; }"),
    narrow("root page", page("Promise<{ q?: string }>"), "`q`", join(NEXT_APP, "app/page.tsx")),
  ],
});
