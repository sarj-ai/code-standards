// vitest: shared-module-graph
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import rule from "../../src/rules/no-duplicate-module-constant.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "no-duplicate-module-constant-"));
const LIST = "['approved', 'rejected', 'withdrawn']";

interface Pair {
  readonly title: string;
  readonly owner: string;
  readonly copy: string;
  readonly ownerPath?: string;
  readonly copyPath?: string;
  readonly packages?: readonly string[];
}

const inBothModules = (title: string, value: string): Pair => ({ title, owner: `export const SHARED = ${value};`, copy: `const SHARED = ${value};` });

const copies: readonly Pair[] = [
  inBothModules("list", LIST),
  inBothModules("table", "{ high: 'High', medium: 'Medium', low: 'Low' }"),
  inBothModules("flags", "{ shouldDirty: true, shouldTouch: true, shouldValidate: true } as const"),
  inBothModules("numbers", "[10, 25, 50, 100] as const"),
  inBothModules("nested rows", "[{ key: 'a', size: 1 }, { key: 'b', size: -2 }]"),
  inBothModules("set", `new Set(${LIST})`),
  inBothModules("map", "new Map([['a', 1], ['b', 2]])"),
  inBothModules("frozen list", `Object.freeze(${LIST})`),
  inBothModules("text", "'Choose a recording of 20 MB or less.'"),
  inBothModules("template without values", "`SELECT id FROM orders`"),
  inBothModules("pattern", "/^ORD-[0-9]{4}-[A-Z]{2}$/u"),
  inBothModules("calculation", "24_000 * 2 * 300 + 44"),
  inBothModules("list with a global name", "['a', 'b', 'c', undefined]"),
  { title: "neither exported", owner: `const SHARED = ${LIST};`, copy: `const SHARED = ${LIST};` },
  { title: "both exported", owner: `export const SHARED = ${LIST};`, copy: `export const SHARED = ${LIST};` },
  { title: "exported in a list", owner: `const SHARED = ${LIST};\nexport { SHARED };`, copy: `const SHARED = ${LIST};` },
  { title: "private name", owner: `const _SHARED = ${LIST};`, copy: `const _SHARED = ${LIST};` },
  { title: "formatting, quotes and types", owner: `export const SHARED: readonly string[] = ${LIST};`, copy: 'const SHARED = [\n  "approved", // first\n  "rejected",\n  "withdrawn",\n] as const satisfies readonly Status[];' },
  { title: "number spelling", owner: "export const SHARED = [1_000, 2_000, 3_000];", copy: "const SHARED = [1000, 2000, 3000];" },
  { title: "same import inside", owner: "import { Status } from 'lib';\nexport const SHARED = [Status.Open, 'a', 'b', 'c'];", copy: "import { Status } from 'lib';\nconst SHARED = [Status.Open, 'a', 'b', 'c'];" },
];

const nearMisses: readonly Pair[] = [
  { title: "only exported copy", owner: `const SHARED = ${LIST};`, copy: `export const SHARED = ${LIST};` },
  { title: "another member", owner: `export const SHARED = ${LIST};`, copy: "const SHARED = ['approved', 'rejected', 'cancelled'];" },
  { title: "another order", owner: `export const SHARED = ${LIST};`, copy: "const SHARED = ['rejected', 'approved', 'withdrawn'];" },
  { title: "another name", owner: `export const CLOSED = ${LIST};`, copy: `const ENDED = ${LIST};` },
  { title: "another import inside", owner: "import { Status } from 'lib-a';\nexport const SHARED = [Status.Open, 'a', 'b', 'c'];", copy: "import { Status } from 'lib-b';\nconst SHARED = [Status.Open, 'a', 'b', 'c'];" },
  { title: "lower-case name", owner: "export const metadata = { title: 'Calls', description: 'All calls', robots: 'noindex' };", copy: "export const metadata = { title: 'Calls', description: 'All calls', robots: 'noindex' };" },
  { title: "let", owner: `export let SHARED = ${LIST};`, copy: `let SHARED = ${LIST};` },
  { title: "constant inside a function", owner: `export const SHARED = ${LIST};`, copy: `export function read() {\n  const SHARED = ${LIST};\n  return SHARED;\n}` },
  inBothModules("two items", "['approved', 'rejected']"),
  inBothModules("empty list", "[]"),
  inBothModules("one number", "30_000"),
  inBothModules("duration", "5 * 60 * 1000"),
  inBothModules("size", "20 * 1024 * 1024"),
  inBothModules("day", "24 * 60 * 60 * 1000"),
  inBothModules("short text", "'Try again'"),
  inBothModules("short pattern", "/^\\d+$/u"),
  inBothModules("pattern that keeps its position", "/[A-Za-z0-9_-]{16,}/gu"),
  inBothModules("template with a value", "`${PREFIX}/orders/closed/today`"),
  inBothModules("placeholder keys", "['row-1', 'row-2', 'row-3', 'row-4']"),
  inBothModules("list with a hole", "['a', , 'b', 'c']"),
  inBothModules("call", `readList(${LIST})`),
  inBothModules("call in a list", "['a', 'b', 'c', read()]"),
  inBothModules("instance", `new Registry(${LIST})`),
  inBothModules("function in a table", "{ a: 'a', b: 'b', c: 'c', read: () => 'd' }"),
  inBothModules("method in a table", "{ a: 'a', b: 'b', c: 'c', read() { return 'd'; } }"),
  inBothModules("computed key", "{ a: 'a', b: 'b', c: 'c', [KEY]: 'd' }"),
  inBothModules("spread", "{ a: 'a', b: 'b', c: 'c', ...REST }"),
  { ...inBothModules("test file", LIST), copyPath: "src/copy.test.ts" },
  { ...inBothModules("owner is a test", LIST), ownerPath: "src/owner.test.ts" },
  { ...inBothModules("story", LIST), copyPath: "src/copy.stories.tsx" },
  { ...inBothModules("owner is a story", LIST), ownerPath: "src/owner.stories.tsx" },
  { title: "owner is generated", owner: `// @generated\nexport const SHARED = ${LIST};`, copy: `const SHARED = ${LIST};` },
  { ...inBothModules("another package", LIST), ownerPath: "packages/one/src/a.ts", copyPath: "packages/two/src/a.ts", packages: ["packages/one", "packages/two"] },
];

function write(path: string, source: string): string {
  const file = join(root, path);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, source);
  return file;
}

function place(pair: Pair, folder: string) {
  for (const nested of ["", ...pair.packages ?? []]) write(join(folder, nested, "package.json"), "{}");
  write(join(folder, pair.ownerPath ?? "src/owner.ts"), `${pair.owner}\n`);
  return { name: pair.title, filename: join(root, folder, pair.copyPath ?? "src/copy.ts"), code: pair.copy };
}

write("named/package.json", "{}");
write("named/src/a.ts", `const SHARED = ${LIST};\n`);
write("named/src/b.ts", `\nexport const SHARED = ${LIST};\n`);

ruleTester({ cwd: root }).run("no-duplicate-module-constant", rule, {
  valid: nearMisses.map((pair, position) => place(pair, `near-${String(position)}`)),
  invalid: [
    ...copies.map((pair, position) => ({ ...place(pair, `copies-${String(position)}`), errors: [{ messageId: "copiedConstant" }] })),
    {
      name: "names the exported copy",
      filename: join(root, "named/src/copy.ts"),
      code: `const SHARED = ${LIST};`,
      errors: [{ messageId: "copiedConstant", data: { name: "SHARED", other: "named/src/b.ts:2" } }],
    },
  ],
});
