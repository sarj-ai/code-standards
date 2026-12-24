import { createRequire } from "node:module";

import { ruleTester, type RuleTester } from "./rules/_tester.js";

const require = createRequire(import.meta.url);
const { default: plugin } = require("../dist/query.js") as {
  default: { rules: Record<string, Parameters<RuleTester["run"]>[1]> };
};
const RULE_NAME = "stable-query-client";
const rule = plugin.rules[RULE_NAME];
if (!rule) throw new Error(`Missing upstream rule ${RULE_NAME}`);

const queryImport = 'import { QueryClient } from "@tanstack/react-query";';
const errors = [{ messageId: "unstable" }];
const component = (body: string) => `export function Providers() {
  ${body}
  return view(client);
}`;
const unstable = component("const client = new QueryClient();");
const stable = (hook: string) => component(`const [client] = ${hook}(() => new QueryClient());`);

ruleTester({ lang: "tsx" }).run(RULE_NAME, rule, {
  valid: [
    { name: "accepts a client kept in state", code: `import { useState } from "react";\n${queryImport}\n${stable("useState")}` },
    { name: "accepts one client per request in a Server Component", code: `${queryImport}\nexport async function Page() { const client = new QueryClient(); return view(client); }` },
    { name: "accepts a client made by a test helper", code: `${queryImport}\nconst renderForm = () => render(new QueryClient());` },
  ],
  invalid: [
    {
      name: "imports useState when the file has no React import",
      code: `"use client";\n${queryImport}\n${unstable}`,
      output: `"use client";\nimport { useState } from "react";\n${queryImport}\n${stable("useState")}`,
      errors,
    },
    {
      name: "adds useState to the named React import",
      code: `import { type ReactNode, useMemo } from "react";\n${queryImport}\n${unstable}`,
      output: `import { type ReactNode, useMemo, useState } from "react";\n${queryImport}\n${stable("useState")}`,
      errors,
    },
    {
      name: "keeps a type-only React import separate",
      code: `import type { ReactNode } from "react";\n${queryImport}\n${unstable}`,
      output: `import { useState } from "react";\nimport type { ReactNode } from "react";\n${queryImport}\n${stable("useState")}`,
      errors,
    },
    {
      name: "calls an aliased useState import",
      code: `import { useState as useLocalState } from "react";\n${queryImport}\n${unstable}`,
      output: `import { useState as useLocalState } from "react";\n${queryImport}\n${stable("useLocalState")}`,
      errors,
    },
    {
      name: "calls useState on the React namespace",
      code: `import * as React from "react";\n${queryImport}\n${unstable}`,
      output: `import * as React from "react";\n${queryImport}\n${stable("React.useState")}`,
      errors,
    },
    {
      name: "imports useState when a local value shadows React",
      code: `import React from "react";\n${queryImport}\n${component("const React = theme;\n  const client = new QueryClient();")}`,
      output: `import { useState } from "react";\nimport React from "react";\n${queryImport}\n${component("const React = theme;\n  const [client] = useState(() => new QueryClient());")}`,
      errors,
    },
    {
      name: "drops the annotation that state infers",
      code: `import { useState } from "react";\n${queryImport}\n${component("const client: QueryClient = new QueryClient();")}`,
      output: `import { useState } from "react";\n${queryImport}\n${stable("useState")}`,
      errors,
    },
    {
      name: "does not fix a client made after an early return",
      code: `${queryImport}\n${component("if (loading) return null;\n  const client = new QueryClient();")}`,
      errors,
    },
    {
      name: "does not fix a client made in a branch",
      code: `${queryImport}\n${component("if (ready) { const client = new QueryClient(); show(client); }")}`,
      errors,
    },
    {
      name: "does not fix when useState means something else",
      code: `import { useState } from "./store";\n${queryImport}\n${unstable}`,
      errors,
    },
    {
      name: "does not fix a client whose options call a hook",
      code: `${queryImport}\n${component("const client = new QueryClient({ defaultOptions: useDefaults() });")}`,
      errors,
    },
    {
      name: "does not drop an annotation wider than the client",
      code: `${queryImport}\n${component("const client: QueryClient & { tag?: string } = new QueryClient();")}`,
      errors,
    },
    {
      name: "does not fix a client passed inline",
      code: `${queryImport}\nexport const Providers = () => <Provider client={new QueryClient()} />;`,
      errors,
    },
  ],
});
