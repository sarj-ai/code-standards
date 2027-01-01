// vitest: shared-module-graph
import rule from "../../src/rules/no-conditional-empty-object-spread.js";
import { ruleTester } from "./_tester.js";

const RULE_TESTER = ruleTester();

RULE_TESTER.run("no-conditional-empty-object-spread", rule, {
  valid: [
    "const value = { ...(enabled ? { a: 1 } : { b: 2 }) };",
    "const value = { ...input };",
    "const value = [...(enabled ? [] : items)];",
    "consume(...(enabled ? [] : items));",
    "const value = { ...(enabled && { a: 1 }) };",
    'const value = "...(enabled ? value : {})";',
    "// @generated\nconst value = { ...(enabled ? { a: 1 } : {}) };",
  ],
  invalid: [
    {
      code: "const FLAGS = { beta: false } as const; type Flags = typeof FLAGS; function read(flags: Flags) { const value = { ...(flags.beta ? { a: 1 } : {}) }; return value; }",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const FLAGS = { beta: false } as const; function read(flags = FLAGS) { const value = { ...(flags.beta ? { a: 1 } : {}) }; return value; }",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "function read({ open = false }: { open?: boolean }) { const value = { ...(open ? { a: 1 } : {}) }; return value; }",
      output: "function read({ open = false }: { open?: boolean }) { const value = { ...(!!open && { a: 1 }) }; return value; }",
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "import { isDev } from \"./flags\"; const value = { ...(isDev ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "import beta from \"./beta\"; const value = { ...(beta ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "class Config { static readonly BETA = false } const value = { ...(Config.BETA ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "class Panel { readonly wide = false; read() { const value = { ...(this.wide ? { a: 1 } : {}) }; return value; } }",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const FLAGS = { beta: false } as const; const F = FLAGS; const value = { ...(F.beta ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const FLAGS = { beta: false } as const; const { beta } = FLAGS; const value = { ...(beta ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const FLAGS = { beta: false } as const; function read(flags: typeof FLAGS) { const value = { ...(flags.beta ? { a: 1 } : {}) }; return value; }",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "let open = false; const value = { ...(open ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "function read({ open }: { open: boolean }) { const value = { ...(open ? { a: 1 } : {}) }; return value; }",
      output: "function read({ open }: { open: boolean }) { const value = { ...(!!open && { a: 1 }) }; return value; }",
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const wide = width > 10; const value = { ...(wide && ready ? { a: 1 } : {}) };",
      output: "const wide = width > 10; const value = { ...(!!(wide && ready) && { a: 1 }) };",
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const FLAGS = { beta: false } as const; const value = { ...(FLAGS.beta ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const FLAGS = Object.freeze({ beta: false }); const value = { ...(FLAGS.beta ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "import { FLAGS } from \"./flags\"; const value = { ...(FLAGS.ui?.beta ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const options = read(); const value = { ...(options?.beta ? { a: 1 } : {}) };",
      output: "const options = read(); const value = { ...(!!options?.beta && { a: 1 }) };",
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "import { DEBUG } from \"./env\"; const value = { ...(DEBUG ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const PROD = false; const value = { ...(PROD || on ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const read = () => ({ ...(DEBUG ? { a: 1 } : {}) }); const DEBUG = false;",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const value = { ...((o.on ?? false) ? { a: 1 } : {}) };",
      output: "const value = { ...(!!(o.on ?? false) && { a: 1 }) };",
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const DEBUG = false; const value = { ...(DEBUG ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const IS_PROD = true; const value = { ...(!IS_PROD ? { a: 1 } : {}) };",
      output: null,
      errors: [{ messageId: "avoid" }],
    },
    {
      code: "const value = { ...(enabled ? { a: 1 } : {}) };", output: "const value = { ...(!!enabled && { a: 1 }) };",
      errors: [
        {
          messageId: "avoid",
        },
      ],
    },
    {
      code: "const value = { ...(enabled ? {} : { a: 1 }) };", output: "const value = { ...(!enabled && { a: 1 }) };",
      errors: [
        {
          messageId: "avoid",
        },
      ],
    },
    {
      code: "const value = { ...((enabled ? { a: 1 } : {})) };", output: "const value = { ...((!!enabled && { a: 1 })) };",
      errors: [
        {
          messageId: "avoid",
        },
      ],
    },
    ...[
      ["hi !== undefined ? { hi } : {}", "hi !== undefined && { hi }"],
      ["hi === undefined ? {} : { hi }", "hi !== undefined && { hi }"],
      ["(hi) != (null) ? {} : { hi }", "(hi) == (null) && { hi }"],
      ["(a === b) === c ? {} : { hi }", "(a === b) !== c && { hi }"],
      ["count > 0 ? { hi } : {}", "count > 0 && { hi }"],
      ["count > 0 ? {} : { hi }", "!(count > 0) && { hi }"],
      ["count + 1 ? { hi } : {}", "!!(count + 1) && { hi }"],
      ["!off ? { hi } : {}", "!off && { hi }"],
      ["!off ? {} : { hi }", "!!off && { hi }"],
      ["!!on ? {} : { hi }", "!on && { hi }"],
      ["!(hi === null) ? { hi } : {}", "hi !== null && { hi }"],
      ["(hi as Hi | undefined) ? {} : { hi }", "!(hi as Hi | undefined) && { hi }"],
      ["a === 1 && !off ? { hi } : {}", "a === 1 && !off && { hi }"],
      ["a === 1 || !off ? { hi } : {}", "(a === 1 || !off) && { hi }"],
      ["a === 1 && !off ? {} : { hi }", "!(a === 1 && !off) && { hi }"],
      ["a === 1 && name ? { hi } : {}", "!!(a === 1 && name) && { hi }"],
      ["has(key) ? { hi } : {}", "!!has(key) && { hi }"],
    ].map(([before, after]) => ({
      code: `const value = { ...(${before}) };`,
      output: `const value = { ...(${after}) };`,
      errors: [{ messageId: "avoid" as const }],
    })),
    {
      code: "const value = { child: { ...(enabled ? input : {}) } };",
      errors: [
        {
          messageId: "avoid",
        },
      ],
    },
  ],
});
