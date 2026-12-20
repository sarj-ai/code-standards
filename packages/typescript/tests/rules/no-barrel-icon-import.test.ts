import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import { NO_BARREL_ICON_IMPORT_DOCUMENTATION } from "../../src/docs/no-barrel-icon-import.js";
import rule from "../../src/rules/no-barrel-icon-import.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noBarrelIconImport" }];
const enumerated = [{ messageId: "noUnguardedIconEnumeration" }];
const client = (body: string) => `"use client";\nexport async function load() {\n${body}\n}\n`;
const HUGE = '"@hugeicons/core-free-icons"';
const PUBLIC_MATCH = NO_BARREL_ICON_IMPORT_DOCUMENTATION.examples[1];

ruleTester({ lang: "tsx" }).run("no-barrel-icon-import", rule, {
  valid: [
    { name: "named lucide-react import", code: "import { Search, User } from 'lucide-react';" },
    { name: "named hugeicons import", code: "import { Search01Icon } from '@hugeicons/core-free-icons';" },
    { name: "type-only namespace import", code: "import type * as Icons from 'lucide-react';" },
    { name: "namespace import from non-icon library", code: "import * as React from 'react';" },
    { name: "already-fixed public example is valid and idempotent", code: PUBLIC_MATCH.fixedFiles[0].source },
    { name: "ternary window guard", code: client(`const entries = typeof window === "undefined" ? [] : Object.entries(await import(${HUGE}));\nreturn entries;`) },
    { name: "reversed ternary window guard", code: client(`return "undefined" === typeof window ? [] : Object.entries(await import(${HUGE}));`) },
    { name: "early return window guard", code: client(`if (typeof window === "undefined") return [];\nconst library = await import(${HUGE});\nreturn Object.entries(library);`) },
    { name: "early throw window guard", code: client(`if (typeof window == "undefined") { throw new Error("browser only"); }\nreturn Object.entries(await import(${HUGE}));`) },
    { name: "browser if branch", code: client(`if (typeof window !== "undefined") { return Object.entries(await import(${HUGE})); }\nreturn [];`) },
    { name: "browser logical guard", code: client(`return typeof window !== "undefined" && Object.entries(await import(${HUGE}));`) },
    { name: "server-only module", code: `export async function load() { return Object.entries(await import(${HUGE})); }` },
    { name: "use client after an import is not a directive", code: `import { x } from "./x";\n"use client";\nexport async function load() { return Object.entries(await import(${HUGE})); }` },
    { name: "mixed client and server directives", code: `"use client";\n"use server";\nexport async function load() { return Object.entries(await import(${HUGE})); }` },
    { name: "selective destructuring", code: client(`const { Search01Icon } = await import(${HUGE});\nreturn Object.entries({ Search01Icon });`) },
    { name: "selective property access", code: client(`return Object.entries((await import(${HUGE})).Search01Icon);`) },
    { name: "non-icon dynamic import", code: client(`return Object.entries(await import("./local-icons"));`) },
    { name: "shadowed Object", code: client(`const Object = { entries: (value: unknown) => [value] };\nreturn Object.entries(await import(${HUGE}));`) },
    { name: "shadowed window is uncertain", code: client(`const window = globalThis;\nreturn typeof window === "undefined" ? [] : Object.entries(await import(${HUGE}));`) },
    { name: "ambiguous browser flag is uncertain", code: `"use client";\nconst isBrowser = typeof window !== "undefined";\nexport async function load() { if (!isBrowser) return [];\nreturn Object.entries(await import(${HUGE})); }` },
    { name: "mutable binding", code: client(`let library = await import(${HUGE});\nreturn Object.entries(library);`) },
    { name: "type-only import query", code: `"use client";\nexport type IconLibrary = typeof import(${HUGE});` },
    { name: "type-only wildcard re-export from icon library", code: "export type * from 'lucide-react';" },
    { name: "named re-export from icon library", code: "export { Search } from 'lucide-react';" },
    { name: "wildcard re-export from non-icon library", code: "export * from './local-icons';" },
    { name: "generated client module", code: `// @generated\n${client(`return Object.entries(await import(${HUGE}));`)}` },
  ],
  invalid: [
    {
      name: "autofixes documented public JSX example",
      code: PUBLIC_MATCH.files[0].source,
      output: PUBLIC_MATCH.fixedFiles[0].source,
      errors: flagged,
    },
    {
      name: "autofixes multiple sorted value and JSX opening/closing members",
      code: [
        "import * as Icons from 'lucide-react';",
        "export const list = [Icons.User, Icons.Search];",
        "export function Toolbar() {",
        "  return <><Icons.AlertCircle size={16} /><Icons.Search>Find</Icons.Search></>;",
        "}",
      ].join("\n"),
      output: [
        "import { AlertCircle, Search, User } from 'lucide-react';",
        "export const list = [User, Search];",
        "export function Toolbar() {",
        "  return <><AlertCircle size={16} /><Search>Find</Search></>;",
        "}",
      ].join("\n"),
      errors: flagged,
    },
    {
      name: "autofixes JSX expression container value reference",
      code: "import * as Icons from \"lucide-react\";\nexport const Toolbar = () => <button data-icon={Icons.Search} />;\n",
      output: "import { Search } from \"lucide-react\";\nexport const Toolbar = () => <button data-icon={Search} />;\n",
      errors: flagged,
    },
    {
      name: "autofixes member property read and method call on the icon itself",
      code: "import * as Icons from \"lucide-react\";\nexport const name = Icons.Search.displayName ?? Icons.Search?.toString();\n",
      output: "import { Search } from \"lucide-react\";\nexport const name = Search.displayName ?? Search?.toString();\n",
      errors: flagged,
    },
    {
      name: "autofixes when an unrelated sibling function defines the same name",
      code: "import * as Icons from \"lucide-react\";\nexport function other() { const Search = 1; return Search; }\nexport function Toolbar() { return <Icons.Search />; }\n",
      output: "import { Search } from \"lucide-react\";\nexport function other() { const Search = 1; return Search; }\nexport function Toolbar() { return <Search />; }\n",
      errors: flagged,
    },
    {
      name: "autofixes multiline import and member expression while preserving trailing comments",
      code: "import\n  * as Icons\nfrom \"lucide-react\"; // keep\nexport const icon = Icons\n  .Search;\n",
      output: "import\n  { Search }\nfrom \"lucide-react\"; // keep\nexport const icon = Search;\n",
      errors: flagged,
    },
    {
      name: "autofixes with CRLF line endings preserved",
      code: "import * as Icons from \"lucide-react\";\r\n\r\nexport function Toolbar() {\r\n  return <Icons.Search />;\r\n}\r\n",
      output: "import { Search } from \"lucide-react\";\r\n\r\nexport function Toolbar() {\r\n  return <Search />;\r\n}\r\n",
      errors: flagged,
    },
    {
      name: "autofixes with Unicode line separators in string literals preserved",
      code: "import * as Icons from \"lucide-react\";\nconst label = \"a\u2028b\u2029c\";\nexport const Toolbar = () => <Icons.Search aria-label={label} />;\n",
      output: "import { Search } from \"lucide-react\";\nconst label = \"a\u2028b\u2029c\";\nexport const Toolbar = () => <Search aria-label={label} />;\n",
      errors: flagged,
    },
    {
      name: "autofixes multiple disjoint icon namespace imports in one file",
      code: "import * as Lucide from \"lucide-react\";\nimport * as Tabler from \"@tabler/icons-react\";\nexport const Toolbar = () => <><Lucide.Search /><Tabler.User /></>;\n",
      output: "import { Search } from \"lucide-react\";\nimport { User } from \"@tabler/icons-react\";\nexport const Toolbar = () => <><Search /><User /></>;\n",
      recursive: true,
      errors: [...flagged, ...flagged],
    },
    {
      name: "autofixes first namespace import and bails out on second when member names collide",
      code: "import * as Lucide from \"lucide-react\";\nimport * as Tabler from \"@tabler/icons-react\";\nexport const Toolbar = () => <><Lucide.Search /><Tabler.Search /></>;\n",
      output: "import { Search } from \"lucide-react\";\nimport * as Tabler from \"@tabler/icons-react\";\nexport const Toolbar = () => <><Search /><Tabler.Search /></>;\n",
      recursive: true,
      errors: [...flagged, ...flagged],
    },

    { name: "namespace import from lucide-react", code: "import * as Icons from 'lucide-react';", output: null, errors: flagged },
    { name: "namespace import from @hugeicons/core-free-icons", code: "import * as Huge from '@hugeicons/core-free-icons';", output: null, errors: flagged },
    { name: "namespace import from @heroicons/react/24/outline", code: "import * as Hero from '@heroicons/react/24/outline';", output: null, errors: flagged },
    { name: "namespace import from react-icons/fi", code: "import * as Feather from 'react-icons/fi';", output: null, errors: flagged },
    { name: "namespace import from @tabler/icons-react", code: "import * as Tabler from '@tabler/icons-react';", output: null, errors: flagged },

    { name: "unguarded enumeration through a const binding", code: client(`const library = await import(${HUGE});\nreturn Object.entries(library).filter(([key]) => key.endsWith("Icon"));`), output: null, errors: enumerated },
    { name: "unguarded direct enumeration", code: client(`return Object.entries(await import("lucide-react"));`), output: null, errors: enumerated },
    { name: "inverted ternary guard", code: client(`return typeof window !== "undefined" ? [] : Object.entries(await import(${HUGE}));`), output: null, errors: enumerated },
    { name: "browser-only early return leaves the server path", code: client(`if (typeof window !== "undefined") return [];\nreturn Object.entries(await import(${HUGE}));`), output: null, errors: enumerated },
    { name: "import runs before a later guard", code: client(`const library = await import(${HUGE});\nif (typeof window === "undefined") return [];\nreturn Object.entries(library);`), output: null, errors: enumerated },
    { name: "one report per enumerated import", code: client(`const library = await import(${HUGE});\nreturn [Object.entries(library), Object.entries(library)];`), output: null, errors: enumerated },

    {
      name: "bails out on default plus namespace specifier",
      code: "import DefaultIcon, * as Icons from \"lucide-react\";\nexport const list = [DefaultIcon, Icons.Search];\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on import attributes",
      code: "import * as Icons from \"lucide-react\" with { type: \"json\" };\nexport const icon = Icons.Search;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on deferred import phase",
      code: "import defer * as Icons from \"lucide-react\";\nexport const icon = Icons.Search;\n",
      output: null,
      errors: flagged,
    },

    {
      name: "bails out on bare value reference",
      code: "import * as Icons from \"lucide-react\";\nexport const keys = [Object.keys(Icons), Icons.Search];\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on re-export of namespace binding",
      code: "import * as Icons from \"lucide-react\";\nexport { Icons };\nexport const icon = Icons.Search;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on type re-export of namespace binding",
      code: "import * as Icons from \"lucide-react\";\nexport type { Icons };\nexport const icon = Icons.Search;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on computed member access",
      code: "import * as Icons from \"lucide-react\";\nexport function pick(key: string) { return Icons[key]; }\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on computed string literal member access",
      code: "import * as Icons from \"lucide-react\";\nexport const icon = Icons[\"Search\"];\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on optional member access on namespace",
      code: "import * as Icons from \"lucide-react\";\nexport const icon = Icons?.Search;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on assignment write to member",
      code: "import * as Icons from \"lucide-react\";\n(Icons.Search as unknown) = null;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on delete of member",
      code: "import * as Icons from \"lucide-react\";\ndelete (Icons.Search as unknown);\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on destructuring assignment to member",
      code: "import * as Icons from \"lucide-react\";\n({ a: Icons.Search } = { a: null } as never);\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on update expression on member",
      code: "import * as Icons from \"lucide-react\";\n(Icons.Search as number)++;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on for-of assignment to member",
      code: "import * as Icons from \"lucide-react\";\nfor (Icons.Search of [] as never[]) {}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on TSQualifiedName type reference",
      code: "import * as Icons from \"lucide-react\";\nexport type Props = Icons.LucideProps;\nexport const icon = Icons.Search;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on TSTypeQuery typeof namespace",
      code: "import * as Icons from \"lucide-react\";\nexport type Lib = typeof Icons;\nexport const icon = Icons.Search;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on interface heritage type reference",
      code: "import * as Icons from \"lucide-react\";\nexport interface Custom extends Icons.LucideProps {}\nexport const icon = Icons.Search;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on bare JSX tag",
      code: "import * as Icons from \"lucide-react\";\nexport const Toolbar = () => <Icons />;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on nested JSX member expression",
      code: "import * as Icons from \"lucide-react\";\nexport const Toolbar = () => <Icons.Search.Sub />;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on lowercase JSX member name that would become an intrinsic HTML tag",
      code: "import * as Icons from \"lucide-react\";\nexport const Toolbar = () => <Icons.search />;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on parenthesized namespace object",
      code: "import * as Icons from \"lucide-react\";\nexport const icon = (Icons).Search;\n",
      output: null,
      errors: flagged,
    },

    {
      name: "bails out when member is direct CallExpression callee",
      code: "import * as Icons from \"lucide-react\";\nexport const result = Icons.Search();\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when parenthesized member is CallExpression callee",
      code: "import * as Icons from \"lucide-react\";\nexport const result = (Icons.Search)();\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when member is optional-called callee",
      code: "import * as Icons from \"lucide-react\";\nexport const result = Icons.Search?.();\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when member is called through TypeScript cast",
      code: "import * as Icons from \"lucide-react\";\nexport const result = (Icons.Search as () => void)();\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when member is TaggedTemplateExpression tag",
      code: "import * as Icons from \"lucide-react\";\nexport const result = Icons.Search`hello`;\n",
      output: null,
      errors: flagged,
    },

    {
      name: "bails out on default member access",
      code: "import * as Icons from \"lucide-react\";\nexport const icon = Icons.default;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on __esModule member access",
      code: "import * as Icons from \"lucide-react\";\nexport const flag = Icons.__esModule;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on JS reserved word member name",
      code: "import * as Icons from \"lucide-react\";\nexport const icon = Icons.class;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on strict-mode reserved word member name",
      code: "import * as Icons from \"lucide-react\";\nexport const icon = Icons.await;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when member name collides with namespace binding name",
      code: "import * as Search from \"lucide-react\";\nexport const Toolbar = () => <Search.Search />;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when member name collides with module-scope value binding",
      code: "import * as Icons from \"lucide-react\";\nconst Search = \"local\";\nexport const pair = [Search, Icons.Search];\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when member name collides with module-scope type binding",
      code: "import * as Icons from \"lucide-react\";\ntype Search = string;\nexport const value: Search = \"ok\";\nexport const Toolbar = () => <Icons.Search />;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when member name is shadowed in reference enclosing scope",
      code: "import * as Icons from \"lucide-react\";\nexport function Toolbar() {\n  const Search = () => null;\n  return [Search, <Icons.Search />];\n}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when member name is type-shadowed in reference enclosing scope",
      code: "import * as Icons from \"lucide-react\";\nexport function Toolbar() {\n  type Search = string;\n  const label: Search = \"find\";\n  return [label, Icons.Search];\n}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when member name would capture a free global value reference",
      code: "import * as Icons from \"lucide-react\";\nexport const pair = [new Map(), Icons.Map];\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when member name would capture a free global type reference",
      code: "import * as Icons from \"lucide-react\";\nexport function Upload(file: File) {\n  return [file, <Icons.File />];\n}\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out when file contains eval",
      code: "import * as Icons from \"lucide-react\";\nexport const run = () => [eval(\"1\"), Icons.Search];\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on comments inside import declaration",
      code: "import /* keep */ * as Icons from \"lucide-react\";\nexport const icon = Icons.Search;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on comments inside member expression",
      code: "import * as Icons from \"lucide-react\";\nexport const icon = Icons /* keep */ .Search;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "bails out on comments inside JSX member expression",
      code: "import * as Icons from \"lucide-react\";\nexport const Toolbar = () => <Icons /* keep */ .Search />;\n",
      output: null,
      errors: flagged,
    },
    {
      name: "wildcard re-export from lucide-react",
      code: "export * from 'lucide-react';",
      output: null,
      errors: flagged,
    },
    {
      name: "namespace re-export from @hugeicons/core-free-icons",
      code: "export * as HugeIcons from '@hugeicons/core-free-icons';",
      output: null,
      errors: flagged,
    },
    {
      name: "unguarded Object.keys enumeration of dynamic icon import in client module",
      code: client(`return Object.keys(await import(${HUGE}));`),
      output: null,
      errors: enumerated,
    },
    {
      name: "unguarded Object.values enumeration of dynamic icon import in client module",
      code: client(`return Object.values(await import(${HUGE}));`),
      output: null,
      errors: enumerated,
    },
    {
      name: "unguarded computed Object['keys'] enumeration of dynamic icon import in client module",
      code: client(`return Object["keys"](await import(${HUGE}));`),
      output: null,
      errors: enumerated,
    },
  ],
});

it("declares safe autofix metadata and executes the documented examples", async () => {
  expect(RULES["no-barrel-icon-import"].documentation.autofix).toBe("safe");
  await expect(verifyRuleExamples(RULES["no-barrel-icon-import"])).resolves.toBeGreaterThan(0);
});
