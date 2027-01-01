import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-delete-from-object-copy.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { RuleTester, ruleTester } from "./_tester.js";

ruleTester().run("no-delete-from-object-copy", rule, {
  valid: [
    "function sanitize(input) { const { id: _id, ...copy } = { ...input }; return copy; }",
    "function maintain(input, cache) { const copy = { ...input }; delete cache.id; return copy; }",
    "function maintain(input) { const copy = { ...input }; publish(copy); delete copy.id; }",
    "function maintain(input, key) { const copy = { ...input }; delete copy[key]; }",
    "function maintain(input) { const copy = { ...input, invalid: true }; delete copy.invalid; }",
    "function reset(node) { delete node.dataset.status; }",
    { filename: "src/generated/scenario.ts", code: "function sanitize(input) { const copy = { ...input }; delete copy.id; }" },
  ],
  invalid: [
    {
      name: "keeps the copy's type where other code can see it",
      code: [
        "function returned(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; return copy; }",
        "function passed(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; send(copy); }",
        "function spread(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; return { ...copy }; }",
        "function assigned(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; let other = copy; other = { title: 'a', id: 'b' }; }",
        "function called(input: { id?: string; run(): void }) { const copy = { ...input }; delete copy.id; copy.run(); }",
        "function method(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; api.send(copy); }",
        "function values(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; Object.values(copy); }",
        "function second(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; JSON.stringify(input, copy); }",
        "function shadowed(input: { id?: string; title: string }, JSON: Api) { const copy = { ...input }; delete copy.id; JSON.stringify(copy); }",
        "function cast(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; JSON.stringify(copy as { id?: string; title: string }); }",
        "function tagged(input: { id?: string; tag: Tag }) { const copy = { ...input }; delete copy.id; copy.tag`x`; }",
        "function generic<K extends string>(input: Record<K, number> & { id?: string; title: string }) { const copy = { ...input }; delete copy.id; return copy.title.length; }",
        "class User { id?: string; title = ''; read() { const copy = { ...this }; delete copy.id; return copy.title; } }",
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 13 }, () => ({ messageId: "omit" })),
    },
    {
      name: "keeps a copy that is read by an unknown key",
      code: "function strip(user, key) { const copy = { ...user }; delete copy.password; return copy[key]; }",
      output: null,
      errors: [{ messageId: "omit" }],
    },
    {
      name: "keeps a copy of a type parameter",
      code: "function strip<T extends { password?: string }>(user: T): T { const copy = { ...user }; delete copy.password; return copy; }",
      output: null,
      errors: [{ messageId: "omit" }],
    },
    {
      name: "autofixes documented public example",
      code: "function sanitize(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; return copy.title; }",
      output: "function sanitize(input: { id?: string; title: string }) { const { id: _id, ...copy } = { ...input }; return copy.title; }",
      errors: [{ messageId: "omit" }],
    },
    {
      name: "autofixes untyped function preserving spread RHS",
      code: "function sanitize(input) { const copy = { ...input }; delete copy.id; return copy.title; }",
      output: "function sanitize(input) { const { id: _id, ...copy } = { ...input }; return copy.title; }",
      errors: [{ messageId: "omit" }],
    },
    {
      name: "autofixes exported function with explicit return type annotation",
      code: [
        "export function sanitize(input: { id?: string; title: string }): string {",
        "  const copy = { ...input };",
        "  delete copy.id;",
        "  return copy.title;",
        "}",
      ].join("\n"),
      output: [
        "export function sanitize(input: { id?: string; title: string }): string {",
        "  const { id: _id, ...copy } = { ...input };",
        "  return copy.title;",
        "}",
      ].join("\n"),
      errors: [{ messageId: "omit" }],
    },
    {
      name: "autofixes exported function without return type when copy is not returned",
      code: [
        "export function sanitize(input: { id?: string; title: string }, sink: (value: unknown) => void) {",
        "  const copy = { ...input };",
        "  delete copy.id;",
        "  sink(copy.title);",
        "  return true;",
        "}",
      ].join("\n"),
      output: [
        "export function sanitize(input: { id?: string; title: string }, sink: (value: unknown) => void) {",
        "  const { id: _id, ...copy } = { ...input };",
        "  sink(copy.title);",
        "  return true;",
        "}",
      ].join("\n"),
      errors: [{ messageId: "omit" }],
    },
    {
      name: "autofixes private method on exported class and subsequent reads of other properties",
      code: [
        "export class OrderService {",
        "  private sanitize(input: { id?: string; title: string }) {",
        "    const copy = { ...input };",
        "    delete copy.id;",
        "    return copy.title;",
        "  }",
        "}",
      ].join("\n"),
      output: [
        "export class OrderService {",
        "  private sanitize(input: { id?: string; title: string }) {",
        "    const { id: _id, ...copy } = { ...input };",
        "    return copy.title;",
        "  }",
        "}",
      ].join("\n"),
      errors: [{ messageId: "omit" }],
    },
    {
      name: "preserves multiline spread expression verbatim",
      code: [
        "function sanitize(input: { id?: string; title: string }) {",
        "  const copy = {",
        "    ...input,",
        "  };",
        "  delete copy.id;",
        "  return copy.title;",
        "}",
      ].join("\n"),
      output: [
        "function sanitize(input: { id?: string; title: string }) {",
        "  const { id: _id, ...copy } = {",
        "    ...input,",
        "  };",
        "  return copy.title;",
        "}",
      ].join("\n"),
      errors: [{ messageId: "omit" }],
    },
    {
      name: "preserves CRLF endings, Unicode line separators in strings, and surrounding comments",
      code:
        "function sanitize(input: { id?: string; title: string }) {\r\n" +
        "  const sep = \"a\u2028b\u2029c\";\r\n" +
        "  // leading\r\n" +
        "  const copy = { ...input };\r\n" +
        "  delete copy.id; // trailing\r\n" +
        "  return copy.title + sep;\r\n" +
        "}\r\n",
      output:
        "function sanitize(input: { id?: string; title: string }) {\r\n" +
        "  const sep = \"a\u2028b\u2029c\";\r\n" +
        "  // leading\r\n" +
        "  const { id: _id, ...copy } = { ...input }; // trailing\r\n" +
        "  return copy.title + sep;\r\n" +
        "}\r\n",
      errors: [{ messageId: "omit" }],
    },
    {
      name: "preserves physical-line Unicode separators around statements",
      code: "function sanitize(input: { id?: string; title: string }) {\u2028  const copy = { ...input };\u2028  delete copy.id;\u2028  return copy.title;\u2029}",
      output: "function sanitize(input: { id?: string; title: string }) {\u2028  const { id: _id, ...copy } = { ...input };\u2028  return copy.title;\u2029}",
      errors: [{ messageId: "omit" }],
    },
    {
      name: "preserves ASI style when both statements omit semicolons",
      code: [
        "function sanitize(input: { id?: string; title: string }) {",
        "  const copy = { ...input }",
        "  delete copy.id",
        "  return copy.title",
        "}",
      ].join("\n"),
      output: [
        "function sanitize(input: { id?: string; title: string }) {",
        "  const { id: _id, ...copy } = { ...input }",
        "  return copy.title",
        "}",
      ].join("\n"),
      errors: [{ messageId: "omit" }],
    },
    {
      name: "autofixes multiple independent findings in one file",
      code: [
        "function sanitizeA(input: { id?: string; title: string }) {",
        "  const copy = { ...input };",
        "  delete copy.id;",
        "  return copy.title;",
        "}",
        "function sanitizeB(a: { id?: string; title: string }, b: { secret?: string; name: string }) {",
        "  const first = { ...a };",
        "  delete first.id;",
        "  const second = { ...b };",
        "  delete second.secret;",
        "  return [first.title, JSON.stringify(second)];",
        "}",
      ].join("\n"),
      output: [
        "function sanitizeA(input: { id?: string; title: string }) {",
        "  const { id: _id, ...copy } = { ...input };",
        "  return copy.title;",
        "}",
        "function sanitizeB(a: { id?: string; title: string }, b: { secret?: string; name: string }) {",
        "  const { id: _id, ...first } = { ...a };",
        "  const { secret: _secret, ...second } = { ...b };",
        "  return [first.title, JSON.stringify(second)];",
        "}",
      ].join("\n"),
      errors: [{ messageId: "omit" }, { messageId: "omit" }, { messageId: "omit" }],
    },
    {
      name: "autofixes first pair and leaves second unfixed when same scope deletes same property twice",
      code: [
        "function sanitizeBoth(a: { id?: string; title: string }, b: { id?: string; title: string }) {",
        "  const first = { ...a };",
        "  delete first.id;",
        "  const second = { ...b };",
        "  delete second.id;",
        "  return [first.title, JSON.stringify(second)];",
        "}",
      ].join("\n"),
      output: [
        "function sanitizeBoth(a: { id?: string; title: string }, b: { id?: string; title: string }) {",
        "  const { id: _id, ...first } = { ...a };",
        "  const second = { ...b };",
        "  delete second.id;",
        "  return [first.title, JSON.stringify(second)];",
        "}",
      ].join("\n"),
      errors: [{ messageId: "omit" }, { messageId: "omit" }],
    },
    {
      name: "autofixes first delete when followed by delete of a different property",
      code: [
        "function sanitize(input: { id?: string; secret?: string; title: string }) {",
        "  const copy = { ...input };",
        "  delete copy.id;",
        "  delete copy.secret;",
        "  return copy.title;",
        "}",
      ].join("\n"),
      output: [
        "function sanitize(input: { id?: string; secret?: string; title: string }) {",
        "  const { id: _id, ...copy } = { ...input };",
        "  delete copy.secret;",
        "  return copy.title;",
        "}",
      ].join("\n"),
      errors: [{ messageId: "omit" }],
    },
    {
      name: "bails out when copy declaration has a type annotation",
      code: "function sanitize(input: { id?: string; title: string }) { const copy: { id?: string; title: string } = { ...input }; delete copy.id; return copy.title; }",
      output: null,
      errors: [{ messageId: "omit" }],
    },
    {
      name: "bails out on computed property access",
      code: "function sanitize(input) { const copy = { ...input }; delete copy['id']; return copy.title; }",
      output: null,
      errors: [{ messageId: "omit" }],
    },
    {
      name: "bails out on non-ASCII, Unicode-escaped, reserved, and prototype-sensitive property names",
      code: [
        "function f1(input: Record<string, unknown>) { const copy = { ...input }; delete copy.café; return copy.title; }",
        "function f2(input: Record<string, unknown>) { const copy = { ...input }; delete copy.i\\u0064; return copy.title; }",
        "function f3(input: Record<string, unknown>) { const copy = { ...input }; delete copy.default; return copy.title; }",
        "function f4(input: Record<string, unknown>) { const copy = { ...input }; delete copy.__proto__; return copy.title; }",
        "function f5(input: Record<string, unknown>) { const copy = { ...input }; delete copy.constructor; return copy.title; }",
        "function f6(input: Record<string, unknown>) { const copy = { ...input }; delete copy.prototype; return copy.title; }",
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 6 }, () => ({ messageId: "omit" })),
    },
    {
      name: "bails out on erased TypeScript wrapper around delete target",
      code: "function sanitize(input: { id?: string; title: string }) { const copy = { ...input }; delete (copy.id as string | undefined); return copy.title; }",
      output: null,
      errors: [{ messageId: "omit" }],
    },
    {
      name: "bails out when copy has any later reference accessing the deleted property",
      code: [
        "function readDot(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; return copy.id; }",
        "function readOpt(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; return copy?.id; }",
        "function readBracket(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; return copy['id']; }",
        "function writeDot(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; copy.id = 'x'; return copy.title; }",
        "function destructureLater(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; const { id } = copy; return id; }",
        "function deleteTwice(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; delete copy.id; return copy.title; }",
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 6 }, () => ({ messageId: "omit" })),
    },
    {
      name: "bails out when copy is referenced in a TSTypeQuery",
      code: [
        "function withTypeof(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; type Copy = typeof copy; const out: Copy = copy; return out; }",
        "function withKeyofTypeof(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; type Key = keyof typeof copy; return copy.title; }",
        "function withQualifiedTypeof(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; type Title = typeof copy.title; return copy.title; }",
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 3 }, () => ({ messageId: "omit" })),
    },
    {
      name: "bails out when _<prop> collides with any binding or reference in enclosing, current, or nested scopes",
      code: [
        "const _id = 'outer';",
        "function outerCollision(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; return copy.title; }",
        "function paramCollision(input: { secret?: string; title: string }, _secret: string) { const copy = { ...input }; delete copy.secret; return copy.title; }",
        "function siblingCollision(input: { token?: string; title: string }) { const copy = { ...input }; delete copy.token; const _token = 1; return [copy.title, _token]; }",
        "function copyNameCollision(input: { key?: string; title: string }) { const _key = { ...input }; delete _key.key; return _key.title; }",
        "function nestedCollision(input: { tag?: string; title: string }) { const copy = { ...input }; delete copy.tag; if (copy.title) { const _tag = 1; return _tag; } return copy.title; }",
        "function globalRefCollision(input: { ref?: string; title: string }) { const copy = { ...input }; delete copy.ref; console.log(_ref); return copy.title; }",
        "function typeCollision(input: { code?: string; title: string }) { type _code = string; const copy = { ...input }; delete copy.code; return copy.title; }",
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 7 }, () => ({ messageId: "omit" })),
    },
    {
      name: "bails out when eval is present in the file",
      code: "function sanitize(input: { id?: string; title: string }) { const copy = { ...input }; delete copy.id; eval('copy'); return copy.title; }",
      output: null,
      errors: [{ messageId: "omit" }],
    },
    {
      name: "bails out when comments exist inside or between the two statements",
      code: [
        "function insideInit(input: { id?: string; title: string }) { const copy = { /* keep */ ...input }; delete copy.id; return copy.title; }",
        "function betweenLines(input: { id?: string; title: string }) {\n  const copy = { ...input };\n  // rationale\n  delete copy.id;\n  return copy.title;\n}",
        "function trailingInit(input: { id?: string; title: string }) {\n  const copy = { ...input }; // copy first\n  delete copy.id;\n  return copy.title;\n}",
        "function insideDelete(input: { id?: string; title: string }) { const copy = { ...input }; delete /* drop */ copy.id; return copy.title; }",
      ].join("\n"),
      output: null,
      errors: Array.from({ length: 4 }, () => ({ messageId: "omit" })),
    },
    {
      name: "reports on the delete line with no fix when an inline suppression comment sits above delete",
      code: [
        "function sanitize(input: { id?: string; title: string }) {",
        "  const copy = { ...input };",
        "  // eslint-disable-next-line @sarj/no-delete-from-object-copy -- intentional",
        "  delete copy.id;",
        "  return copy.title;",
        "}",
      ].join("\n"),
      output: null,
      errors: [{ messageId: "omit", line: 4 }],
    },
  ],
});

new RuleTester({
  eslintCompat: true,
  languageOptions: { sourceType: "script", parserOptions: { lang: "js" } },
}).run("no-delete-from-object-copy with-statement guard", rule, {
  valid: [],
  invalid: [
    {
      name: "bails out when with statement is present",
      code: "function sanitize(input, scope) { with (scope) { const copy = { ...input }; delete copy.id; return copy.title; } }",
      output: null,
      errors: [{ messageId: "omit" }],
    },
  ],
});

it("declares safe autofix metadata and executes the documented examples", async () => {
  expect(RULES["no-delete-from-object-copy"].documentation.autofix).toBe("safe");
  await expect(verifyRuleExamples(RULES["no-delete-from-object-copy"])).resolves.toBeGreaterThan(0);
});
