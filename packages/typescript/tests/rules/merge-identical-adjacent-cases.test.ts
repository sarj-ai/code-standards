import rule from "../../src/rules/merge-identical-adjacent-cases.js";
import { ruleTester } from "./_tester.js";

const error = { messageId: "mergeCases" } as const;

ruleTester().run("merge-identical-adjacent-cases", rule, {
  valid: [
    "function label(x: string) { switch (x) { case 'a': return x; case 'b': return x; } }",
    "function label(x: string) { switch (x) { case 'a': return 1; default: return 1; } }",
    "function label(x: string) { switch (x) { case 'a': return 1; // protocol note\n case 'b': return 1; } }",
    "function label(x: string) { switch (x) { case 'a': return 1; case 'b': return 2; } }",
  ],
  invalid: [
    {
      code: "function label(x: string) { switch (x) { case 'a': return 1; case 'b': return 1; case 'c': return 1; } }",
      output: "function label(x: string) { switch (x) { case 'a': case 'b': case 'c': return 1; } }",
      errors: [error],
    },
    {
      code: [
        "function label(x: string) {",
        "  switch (x) {",
        "    case 'a':",
        "      return 1;",
        "    case 'b':",
        "      return 1;",
        "  }",
        "}",
      ].join("\n"),
      output: [
        "function label(x: string) {",
        "  switch (x) {",
        "    case 'a':",
        "    case 'b':",
        "      return 1;",
        "  }",
        "}",
      ].join("\n"),
      errors: [error],
    },
  ],
});
