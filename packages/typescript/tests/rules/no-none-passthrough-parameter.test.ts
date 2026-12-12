import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-none-passthrough-parameter.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester({ lang: "tsx" }).run("no-none-passthrough-parameter", rule, {
  valid: [
    {
      filename: "src/format.ts",
      code: `
        export function trimLabel(value: string): string {
          return value.trim();
        }
      `,
    },
    {
      filename: "src/mapped-default.ts",
      code: `
        export function labelOf(name: string | null): string {
          if (name === null) return "unnamed";
          return name.trim();
        }
      `,
    },
    {
      filename: "src/boolean-flag.ts",
      code: `
        export function describeFlag(enabled: boolean | undefined): string | null {
          if (!enabled) return null;
          return String(enabled);
        }
      `,
    },
    {
      filename: "src/react-component.tsx",
      code: `
        export function Badge(props: { readonly label: string | null }) {
          if (props === null) return null;
          return <span>{props.label}</span>;
        }
      `,
    },
    {
      filename: "src/react-hook.ts",
      code: `
        export function useLabel(value: string | undefined): string | null {
          if (!value) return null;
          return value.toUpperCase();
        }
      `,
    },
    {
      filename: "src/callback-handler.tsx",
      code: `
        export function Picker(props: { readonly onPick: (fn: (v: string | null) => void) => void }) {
          const handleChange = (value: string | null) => {
            if (value === null) return;
            console.log(value.trim());
          };
          props.onPick(handleChange);
          return null;
        }
      `,
    },
    {
      filename: "src/recursive.ts",
      code: `
        interface Node { readonly next: Node | null; readonly name: string; }
        export function tailName(node: Node | null): string | null {
          if (node === null) return null;
          return node.next === null ? node.name : tailName(node.next);
        }
      `,
    },
    {
      filename: "src/format.test.ts",
      code: `
        export function trimLabel(value: string | undefined): string | null {
          if (!value) return null;
          return value.trim();
        }
      `,
    },
  ],
  invalid: [
    {
      filename: "src/passthrough-falsy.ts",
      code: `
        export function parseConfig(raw: string | undefined): Record<string, unknown> | null {
          if (!raw) return null;
          return JSON.parse(raw) as Record<string, unknown>;
        }
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-null.ts",
      code: `
        export function summarize(item: { readonly title: string } | null): string | null {
          if (item === null) return null;
          return item.title.toUpperCase();
        }
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-void.ts",
      code: `
        export function release(session: { close(): void } | null): void {
          if (session === null) return;
          session.close();
        }
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-optional.ts",
      code: `
        export function originOf(url?: string): string | null {
          if (url === undefined) return null;
          return new URL(url).origin;
        }
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-empty-string.ts",
      code: `
        export function uppercase(text: string | null): string {
          if (text === null) return "";
          return text.toUpperCase();
        }
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-none-passthrough-parameter"])).resolves.toBeGreaterThan(0);
});
