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
      filename: "src/mapped-empty-string.ts",
      code: `
        export function uppercase(text: string | null): string {
          if (text === null) return "";
          return text.toUpperCase();
        }
      `,
    },
    {
      filename: "src/mapped-empty-string-ternary.ts",
      code: `
        export const byActor = (actor: string | null): string =>
          actor === null ? "" : \` by \${actor}\`;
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
      filename: "src/react-ternary-jsx.tsx",
      code: `
        export const renderBadge = (label: string | null) =>
          label === null ? null : <span>{label}</span>;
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
      filename: "src/exported-callback-ref.ts",
      code: `
        interface EventPayload { readonly path: string; }
        function redact(path: string): string { return path.trim(); }
        export const hooks = [sanitizeEvent];
        export function sanitizeEvent(event: EventPayload | null): EventPayload | null {
          if (event === null) return null;
          return { ...event, path: redact(event.path) };
        }
      `,
    },
    {
      filename: "src/ternary-callback-ref.ts",
      code: `
        const convert = (item: string | null): string | null =>
          item === null ? null : item.trim();
        export const cleaned = ["a", null].map(convert);
      `,
    },
    {
      filename: "src/interface-method.ts",
      code: `
        export interface AssetStore {
          cacheAvatar(id: string, rawUrl: string | null): Promise<string | null>;
        }
        export class RemoteAssetStore implements AssetStore {
          async cacheAvatar(id: string, rawUrl: string | null): Promise<string | null> {
            if (!rawUrl) return null;
            return Promise.resolve(\`\${id}:\${rawUrl}\`);
          }
        }
      `,
    },
    {
      filename: "src/subclass-method.ts",
      code: `
        class BaseFormatter {
          format(value: string | null): string | null {
            return value;
          }
        }
        export class UpperFormatter extends BaseFormatter {
          format(value: string | null): string | null {
            if (value === null) return null;
            return value.toUpperCase();
          }
        }
      `,
    },
    {
      filename: "src/partial-nullish-guard.ts",
      code: `
        function renderMaybeUndefined(value: string | undefined): string | null {
          return value ?? null;
        }
        export function formatOptional(value: string | null | undefined): string | null {
          if (value === null) return null;
          return renderMaybeUndefined(value);
        }
      `,
    },
    {
      filename: "src/compound-ternary-predicate.ts",
      code: `
        export const maybeTrim = (value: string | null, enabled: boolean): string | null =>
          value !== null && enabled ? value.trim() : null;
      `,
    },
    {
      filename: "src/logical-and-boolean-predicate.ts",
      code: `
        export const hasItems = (items: readonly string[] | null): boolean =>
          items !== null && items.length > 0;
      `,
    },
    {
      filename: "src/logical-and-number.ts",
      code: `
        export const double = (value: number | null): number | null => value && value * 2;
      `,
    },
    {
      filename: "src/logical-and-callback-ref.ts",
      code: `
        interface Capture { readonly path: string; }
        export const options = { beforeSend: [redact] };
        export function redact(capture: Capture | null): Capture | null {
          return capture && { ...capture, path: "" };
        }
      `,
    },
    {
      filename: "src/recursive.ts",
      code: `
        interface ListNode { readonly next: ListNode | null; readonly name: string; }
        export function tailName(node: ListNode | null): string | null {
          if (node === null) return null;
          return node.next === null ? node.name : tailName(node.next);
        }
      `,
    },
    {
      filename: "src/recursive-class-method.ts",
      code: `
        interface ListNode { readonly next: ListNode | null; readonly name: string; }
        export class LinkedList {
          tailName(node: ListNode | null): string | null {
            if (node === null) return null;
            return node.next === null ? node.name : this.tailName(node.next);
          }

          #privateTailName(node: ListNode | null): string | null {
            if (node === null) return null;
            return node.next === null ? node.name : this.#privateTailName(node.next);
          }

          read(node: ListNode | null): string | null {
            return this.#privateTailName(node);
          }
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
      filename: "src/passthrough-ternary-absence.ts",
      code: `
        type Status = "open" | "closed";
        const NOTICES: Record<Status, string> = { open: "Open", closed: "Closed" };
        export const statusNotice = (status: Status | null): string | null =>
          status === null ? null : NOTICES[status];
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-ternary-presence.ts",
      code: `
        interface Item { readonly title: string; }
        function toSummary(item: Item): string { return item.title; }
        export const defaultItem = (item: Item | null): string | null =>
          item ? toSummary(item) : null;
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-block-ternary.ts",
      code: `
        type Reason = "expired" | "revoked";
        const LABELS: Record<Reason, string> = { expired: "Expired", revoked: "Revoked" };
        export function staleLabel(reason: Reason | undefined): string | null {
          return reason === undefined ? null : LABELS[reason];
        }
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-logical-and.ts",
      code: `
        interface Field { readonly name: string; }
        export const renamed = (field: Field | undefined, name: string): Field | undefined =>
          field && { ...field, name };
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-block-logical-and.ts",
      code: `
        interface Item { readonly title: string; }
        export function titleOf(item: Item | null): string | null {
          return item && item.title.trim();
        }
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-export-specifier.ts",
      code: `
        function formatValue(value: string | null): string | null {
          if (value === null) return null;
          return value.trim();
        }
        export { formatValue };
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-private-method-on-implements.ts",
      code: `
        interface SomeContract { run(): void; }
        export class Worker implements SomeContract {
          run(): void {
            this.#normalize(null);
          }

          #normalize(value: string | null): string | null {
            if (value === null) return null;
            return value.trim();
          }
        }
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
    {
      filename: "src/passthrough-combined-typeof-null.ts",
      code: `
        export function cleanInput(value: (string | null) | undefined): string | null {
          if (typeof value === "undefined" || value === null) return null;
          return value.trim();
        }
      `,
      errors: [{ messageId: "noNonePassthroughParameter" }],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-none-passthrough-parameter"])).resolves.toBeGreaterThan(0);
});
