import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-renamed-default-import.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "no-renamed-default-import-"));
mkdirSync(join(root, "src"));
writeFileSync(
  join(root, "src/serialize.ts"),
  "export const extra = 1;\nexport default function serializesState(state: string): string {\n  return state;\n}\n",
);
writeFileSync(
  join(root, "src/serialize-copy.ts"),
  "export default function serializesState(state: string): string {\n  return state;\n}\n",
);
writeFileSync(
  join(root, "src/parse.ts"),
  "export default function parsesState(raw: string): string {\n  return raw;\n}\n",
);
writeFileSync(
  join(root, "src/serializer-class.ts"),
  "export default class StateSerializer {\n  format(state: string): string {\n    return state;\n  }\n}\n",
);
writeFileSync(
  join(root, "src/panel.tsx"),
  "export default function Panel({ children }: { children?: string }) {\n  return <div>{children}</div>;\n}\n",
);
writeFileSync(
  join(root, "src/lower-panel.tsx"),
  "export default function panel() {\n  return <div />;\n}\n",
);
writeFileSync(
  join(root, "src/fetch-helper.ts"),
  "export default function fetch(url: string): string {\n  return url;\n}\n",
);
writeFileSync(
  join(root, "src/response-class.ts"),
  "export default class Response {\n  readonly ok = true;\n}\n",
);
writeFileSync(join(root, "src/values.ts"), "const limit = 3;\nexport default limit;\n");

const at = (path: string): string => join(root, path);
const TSX = { parserOptions: { lang: "tsx" as const } };
const flagged = [{ messageId: "renamedDefault" }];
const flaggedTwice = [{ messageId: "renamedDefault" }, { messageId: "renamedDefault" }];

ruleTester({ cwd: root }).run("no-renamed-default-import", rule, {
  valid: [
    { filename: at("src/main.ts"), code: "import serializesState from './serialize';\nserializesState('ready');\n" },
    { filename: at("src/main.ts"), code: "import StateSerializer from './serializer-class';\nexport const s = new StateSerializer();\n" },
    { filename: at("src/main.ts"), code: "import maximum from './values';\nexport const value = maximum;\n" },
    { filename: at("src/main.ts"), code: "import type serializeState from './serialize';\n" },
    { filename: at("src/main.tsx"), languageOptions: TSX, code: "import Panel from './panel';\nexport const el = <Panel>ok</Panel>;\n" },
  ],
  invalid: [
    {
      name: "public documented match example",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport const text = serializeState('ready');\n",
      output: "import serializesState from './serialize';\nexport const text = serializesState('ready');\n",
      errors: flagged,
    },
    {
      name: "renames default function import with .js specifier",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize.js';\nserializeState('ready');\n",
      output: "import serializesState from './serialize.js';\nserializesState('ready');\n",
      errors: flagged,
    },
    {
      name: "renames default class import in new, instanceof, and extends positions",
      filename: at("src/main.ts"),
      code: "import LocalSerializer from './serializer-class';\nclass Child extends LocalSerializer {}\nexport const item = new LocalSerializer();\nexport const isMatch = item instanceof LocalSerializer;\nexport const child = new Child();\n",
      output: "import StateSerializer from './serializer-class';\nclass Child extends StateSerializer {}\nexport const item = new StateSerializer();\nexport const isMatch = item instanceof StateSerializer;\nexport const child = new Child();\n",
      errors: flagged,
    },
    {
      name: "renames default specifier alongside named specifiers",
      filename: at("src/main.ts"),
      code: "import serializeState, { extra } from './serialize';\nexport const result = serializeState(String(extra));\n",
      output: "import serializesState, { extra } from './serialize';\nexport const result = serializesState(String(extra));\n",
      errors: flagged,
    },
    {
      name: "renames unused default import",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport const ready = true;\n",
      output: "import serializesState from './serialize';\nexport const ready = true;\n",
      errors: flagged,
    },
    {
      name: "renames value uses while leaving property names untouched",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nconst holder = { serializeState: 1, fn: serializeState, [serializeState.name]: serializeState('a') };\nexport const out = holder.serializeState + holder.fn('b');\n",
      output: "import serializesState from './serialize';\nconst holder = { serializeState: 1, fn: serializesState, [serializesState.name]: serializesState('a') };\nexport const out = holder.serializeState + holder.fn('b');\n",
      errors: flagged,
    },
    {
      name: "allows unrelated sibling function declaring target name",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport function run() { return serializeState('ready'); }\nexport function other() { const serializesState = 1; return serializesState; }\n",
      output: "import serializesState from './serialize';\nexport function run() { return serializesState('ready'); }\nexport function other() { const serializesState = 1; return serializesState; }\n",
      errors: flagged,
    },
    {
      name: "renames JSX component with matching uppercase leading capitalization",
      filename: at("src/main.tsx"),
      languageOptions: TSX,
      code: "import Card from './panel';\nexport const view = <><Card /><Card>hello</Card></>;\n",
      output: "import Panel from './panel';\nexport const view = <><Panel /><Panel>hello</Panel></>;\n",
      errors: flagged,
    },
    {
      name: "renames JSX member expression opening and closing tags",
      filename: at("src/main.tsx"),
      languageOptions: TSX,
      code: "import Card from './panel';\nexport const view = <Card.Header>hello</Card.Header>;\n",
      output: "import Panel from './panel';\nexport const view = <Panel.Header>hello</Panel.Header>;\n",
      errors: flagged,
    },
    {
      name: "preserves multiline layout, CRLF endings, and Unicode line separator in string",
      filename: at("src/main.ts"),
      code: "import\r\n  serializeState\r\nfrom './serialize';\r\nconst sep = \"a\u2028b\";\r\nexport const out = serializeState(\r\n  sep,\r\n);\r\n",
      output: "import\r\n  serializesState\r\nfrom './serialize';\r\nconst sep = \"a\u2028b\";\r\nexport const out = serializesState(\r\n  sep,\r\n);\r\n",
      errors: flagged,
    },
    {
      name: "preserves adjacent comments around specifier and references",
      filename: at("src/main.ts"),
      code: "import /* lead */ serializeState /* trail */ from './serialize';\nexport const out = /* call */ serializeState('ready');\n",
      output: "import /* lead */ serializesState /* trail */ from './serialize';\nexport const out = /* call */ serializesState('ready');\n",
      errors: flagged,
    },
    {
      name: "renames multiple distinct non-interleaved findings in a single pass",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport const first = serializeState('ready');\nimport parseState from './parse';\nexport const second = parseState('ready');\n",
      output: "import serializesState from './serialize';\nexport const first = serializesState('ready');\nimport parsesState from './parse';\nexport const second = parsesState('ready');\n",
      errors: flaggedTwice,
    },
    {
      name: "renames multiple interleaved distinct findings across fix passes",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nimport parseState from './parse';\nexport const out = serializeState(parseState('ready'));\n",
      output: "import serializesState from './serialize';\nimport parsesState from './parse';\nexport const out = serializesState(parsesState('ready'));\n",
      recursive: true,
      errors: flaggedTwice,
    },
    {
      name: "autofixes first and bails out on second when two imports target the same declared name",
      filename: at("src/main.ts"),
      code: "import first from './serialize';\nimport second from './serialize-copy';\nexport const out = first('a') + second('b');\n",
      output: "import serializesState from './serialize';\nimport second from './serialize-copy';\nexport const out = serializesState('a') + second('b');\n",
      errors: flaggedTwice,
    },
    {
      name: "bails out when local is re-exported via ExportSpecifier",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport { serializeState };\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when local is re-exported via aliased ExportSpecifier",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport { serializeState as run };\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when local is re-exported via type ExportSpecifier",
      filename: at("src/main.ts"),
      code: "import LocalSerializer from './serializer-class';\nexport { type LocalSerializer };\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when local is re-exported via ExportDefaultDeclaration",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport default serializeState;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when local is re-exported via TSExportAssignment",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport = serializeState;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when local is used in a shorthand object property",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport const api = { serializeState };\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when JSX element leading capitalization differs",
      filename: at("src/main.tsx"),
      languageOptions: TSX,
      code: "import Panel from './lower-panel';\nexport const view = <Panel />;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when local is referenced in TSTypeReference",
      filename: at("src/main.ts"),
      code: "import LocalSerializer from './serializer-class';\nexport const instance: LocalSerializer = new LocalSerializer();\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when local is referenced in TSTypeQuery",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport type Fn = typeof serializeState;\nexport const out = serializeState('ready');\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when local is referenced in TSClassImplements",
      filename: at("src/main.ts"),
      code: "import LocalSerializer from './serializer-class';\nexport class Custom implements LocalSerializer {\n  format(state: string): string { return state; }\n}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when local is referenced in TSInterfaceHeritage",
      filename: at("src/main.ts"),
      code: "import LocalSerializer from './serializer-class';\nexport interface Custom extends LocalSerializer {\n  extra: boolean;\n}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when declared name is already bound as a module value",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nconst serializesState = 1;\nexport const out = serializeState(String(serializesState));\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when declared name is already bound as a module type",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\ntype serializesState = string;\nexport const out: serializesState = serializeState('ready');\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when declared name is referenced as a global value",
      filename: at("src/main.ts"),
      code: "import customFetch from './fetch-helper';\nexport const a = fetch('/api');\nexport const b = customFetch('/local');\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when declared name is referenced as a global type",
      filename: at("src/main.ts"),
      code: "import CustomResponse from './response-class';\nexport function check(res: Response) {\n  return res.ok && new CustomResponse().ok;\n}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when declared name is shadowed by parameter in enclosing scope",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport function run(serializesState: number) {\n  return serializeState(String(serializesState));\n}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when declared name is shadowed by local const in enclosing block including TDZ",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport function run() {\n  const first = serializeState('ready');\n  const serializesState = 1;\n  return first + String(serializesState);\n}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when declared name is shadowed in outer closure enclosing reference",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport function outer() {\n  const serializesState = 1;\n  return () => serializeState(String(serializesState));\n}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when declared name is shadowed by catch binding enclosing reference",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport function safeRun(fn: () => void) {\n  try {\n    fn();\n  } catch (serializesState) {\n    return serializeState(String(serializesState));\n  }\n  return '';\n}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when eval exists in the file",
      filename: at("src/main.ts"),
      code: "import serializeState from './serialize';\nexport const out = serializeState('ready');\nexport const run = (code: string) => eval(code);\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when local binding uses a Unicode escape",
      filename: at("src/main.ts"),
      code: "import \\u0073erializeState from './serialize';\nexport const out = serializeState('ready');\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on declaration merging with local interface",
      filename: at("src/main.ts"),
      code: "import LocalSerializer from './serializer-class';\ninterface LocalSerializer { extra?: string }\nexport const out = new LocalSerializer();\n",
      output: null,
      errors: flagged,
    },
    {
      name: "reports on the import specifier line for directive suppression",
      filename: at("src/main.ts"),
      code: "// eslint-disable-next-line @sarj/no-renamed-default-import -- intentional\nimport serializeState from './serialize';\nexport const out = serializeState('ready');\n",
      output: "// eslint-disable-next-line @sarj/no-renamed-default-import -- intentional\nimport serializesState from './serialize';\nexport const out = serializesState('ready');\n",
      errors: [{ messageId: "renamedDefault", line: 2 }],
    },
  ],
});

it("declares safe autofix policy and executes the documented examples", async () => {
  expect(RULES["no-renamed-default-import"].documentation.autofix).toBe("safe");
  await expect(verifyRuleExamples(RULES["no-renamed-default-import"])).resolves.toBeGreaterThan(0);
});
