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
      output: "const value = { ...(!!(o.on ?? false) && ({ a: 1 })) };",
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
      code: "const value = { ...(enabled ? { a: 1 } : {}) };", output: "const value = { ...(!!(enabled) && ({ a: 1 })) };",
      errors: [
        {
          messageId: "avoid",
        },
      ],
    },
    {
      code: "const value = { ...(enabled ? {} : { a: 1 }) };", output: "const value = { ...(!(enabled) && ({ a: 1 })) };",
      errors: [
        {
          messageId: "avoid",
        },
      ],
    },
    {
      code: "const value = { ...((enabled ? { a: 1 } : {})) };", output: "const value = { ...((!!(enabled) && ({ a: 1 }))) };",
      errors: [
        {
          messageId: "avoid",
        },
      ],
    },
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
