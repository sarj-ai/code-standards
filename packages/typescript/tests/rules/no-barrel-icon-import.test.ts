import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-barrel-icon-import.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const flagged = [{ messageId: "noBarrelIconImport" }];
const enumerated = [{ messageId: "noUnguardedIconEnumeration" }];
const client = (body: string) => `"use client";\nexport async function load() {\n${body}\n}\n`;
const HUGE = '"@hugeicons/core-free-icons"';

ruleTester().run("no-barrel-icon-import", rule, {
  valid: [
    { name: "named lucide-react import", code: "import { Search, User } from 'lucide-react';" },
    { name: "named hugeicons import", code: "import { Search01Icon } from '@hugeicons/core-free-icons';" },
    { name: "type-only namespace import", code: "import type * as Icons from 'lucide-react';" },
    { name: "namespace import from non-icon library", code: "import * as React from 'react';" },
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
    { name: "generated client module", code: `// @generated\n${client(`return Object.entries(await import(${HUGE}));`)}` },
  ],
  invalid: [
    { name: "namespace import from lucide-react", code: "import * as Icons from 'lucide-react';", errors: flagged },
    { name: "namespace import from @hugeicons/core-free-icons", code: "import * as Huge from '@hugeicons/core-free-icons';", errors: flagged },
    { name: "namespace import from @heroicons/react/24/outline", code: "import * as Hero from '@heroicons/react/24/outline';", errors: flagged },
    { name: "namespace import from react-icons/fi", code: "import * as Feather from 'react-icons/fi';", errors: flagged },
    { name: "namespace import from @tabler/icons-react", code: "import * as Tabler from '@tabler/icons-react';", errors: flagged },
    { name: "unguarded enumeration through a const binding", code: client(`const library = await import(${HUGE});\nreturn Object.entries(library).filter(([key]) => key.endsWith("Icon"));`), errors: enumerated },
    { name: "unguarded direct enumeration", code: client(`return Object.entries(await import("lucide-react"));`), errors: enumerated },
    { name: "inverted ternary guard", code: client(`return typeof window !== "undefined" ? [] : Object.entries(await import(${HUGE}));`), errors: enumerated },
    { name: "browser-only early return leaves the server path", code: client(`if (typeof window !== "undefined") return [];\nreturn Object.entries(await import(${HUGE}));`), errors: enumerated },
    { name: "import runs before a later guard", code: client(`const library = await import(${HUGE});\nif (typeof window === "undefined") return [];\nreturn Object.entries(library);`), errors: enumerated },
    { name: "one report per enumerated import", code: client(`const library = await import(${HUGE});\nreturn [Object.entries(library), Object.entries(library)];`), errors: enumerated },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-barrel-icon-import"])).resolves.toBeGreaterThan(0);
});
