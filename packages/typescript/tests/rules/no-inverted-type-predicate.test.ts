import { NO_INVERTED_TYPE_PREDICATE_DOCUMENTATION as DOCS } from "../../src/docs/no-inverted-type-predicate.js";
import rule from "../../src/rules/no-inverted-type-predicate.js";
import { ruleTester } from "./_tester.js";

const [checked, inverted] = DOCS.examples;
const error = { messageId: "invertedPredicate" } as const;

ruleTester().run("no-inverted-type-predicate", rule, {
  valid: [
    checked.files[0].source,
    "function isName(value: unknown): value is Name { const parsed = NameSchema.safeParse(value); if (!parsed.success) return false; return parsed.data.length > 0; }",
    "function check(value: unknown): boolean { const parsed = NameSchema.safeParse(value); if (!parsed.success) return true; return false; }",
    "function assertName(value: unknown): asserts value is string { if (typeof value !== 'string') return; }",
    "function isKey(value: string): value is Key { if (value === '') return true; return KEYS.includes(value); }",
    "function isPrimitive(value: unknown): value is Primitive { if (typeof value !== 'object') return true; return value === null; }",
  ],
  invalid: [
    { code: inverted.files[0].source, errors: [error] },
    { code: "const isMedia = (value: unknown): value is Media => { const parsed = MediaSchema.safeParse(value); if (!parsed.success) { return true; } return parsed.data.ok; };", errors: [error] },
    { code: "function isMedia(value: unknown): value is Media { if (!MediaSchema.safeParse(value).success) return true; return false; }", errors: [error] },
  ],
});
