import { createRequire } from "node:module";

import { ruleTester, type RuleTester } from "./rules/_tester.js";

const require = createRequire(import.meta.url);
const { default: plugin } = require("../dist/react-correctness.js") as {
  default: { rules: Record<string, Parameters<RuleTester["run"]>[1]> };
};
const rule = plugin.rules["use-state"];
if (!rule) throw new Error("Missing upstream use-state rule");

const named = 'import { useState } from "react";';
const renamed = 'import { useState as useLocal } from "react";';
const namespace = 'import * as React from "react";';
const errors = [{ messageId: "invalid-initialization" }];
const lazy = `${named} const [ids] = useState<Set<string>>(() => new Set());`;

ruleTester({ lang: "tsx" }).run("use-state", rule, {
  valid: [
    { name: "the fixed initializer is already lazy", code: lazy },
    { name: "does not follow a shadowed alias", code: `${renamed} function useRow(useLocal) { return useLocal(new Set()); }` },
    { name: "respects the lazy check opt-out", code: `${renamed} const [row] = useLocal(new Map());`, options: [{ enforceLazyInitialization: false }] },
    { name: "keeps the upstream cheap conversion exemption", code: `${renamed} const [text] = useLocal(String(value));` },
  ],
  invalid: [
    {
      name: "defers a whole empty set without changing the state type",
      code: `${named} const [ids] = useState<Set<string>>(new Set());`,
      output: lazy,
      errors,
    },
    {
      name: "keeps type arguments and comments on a namespace call",
      code: `${namespace} const [rows] = React.useState(/* initial */ new Map<string, Row>());`,
      output: `${namespace} const [rows] = React.useState(/* initial */ () => new Map<string, Row>());`,
      errors,
    },
    {
      name: "checks an imported alias once",
      code: `${renamed} const [rows] = useLocal(new Map());`,
      output: `${renamed} const [rows] = useLocal(() => new Map());`,
      errors,
    },
    {
      name: "checks a renamed import through a TypeScript wrapper",
      code: `${renamed} const [rows] = useLocal!(new Set());`,
      output: `${renamed} const [rows] = useLocal!(() => new Set());`,
      errors,
    },
    {
      name: "keeps assignment checks on renamed hooks",
      code: `${renamed} const row = useLocal(0);`,
      errors: [{ messageId: "invalid-assignment" }],
    },
    {
      name: "does not replace a nested collection with a function",
      code: `${named} const [data] = useState({ ids: new Set() });`,
      errors,
    },
    {
      name: "does not defer iterating a value",
      code: `${named} const [ids] = useState(new Set(items));`,
      errors,
    },
    {
      name: "does not defer a shadowed constructor",
      code: `${named} function useRow(Map) { return useState(new Map()); }`,
      errors,
    },
    {
      name: "does not assume another library accepts a lazy initializer",
      code: 'import { useState } from "./store"; const [ids] = useState(new Set());',
      errors,
    },
    {
      name: "does not defer a call that could return a function",
      code: `${renamed} const [row] = useLocal(factory());`,
      errors,
    },
  ],
});
