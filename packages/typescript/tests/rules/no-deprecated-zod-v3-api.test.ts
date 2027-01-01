import { expect, it } from "vitest";
import { z } from "zod";

import rule from "../../src/rules/no-deprecated-zod-v3-api.js";
import { ruleTester } from "./_tester.js";

it.each([
  { value: "bad", message: "ZodNumber" },
  { value: 1.5, message: "ZodNumberFormat" },
])("preserves the numeric schema observed by the error callback for $value", ({ value, message }) => {
  const schema = z.object({ amount: z.number().check(z.int()) });

  expect(schema.safeParse({ amount: value }, { error: (issue) => issue.inst?.constructor.name })).toMatchObject({
    success: false,
    error: { issues: [{ path: ["amount"], message }] },
  });
});

it("keeps the result and type of an array when .nonempty() becomes .min(1)", () => {
  const before = z.array(z.string()).nonempty("Add a tag");
  const after: typeof before = z.array(z.string()).min(1, "Add a tag");

  expect(after.safeParse([])).toEqual(before.safeParse([]));
  expect(after.parse(["a"])).toEqual(before.parse(["a"]));
});

ruleTester().run("no-deprecated-zod-v3-api", rule, {
  valid: [
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.strictObject({
          id: z.uuid(),
          versionedId: z.uuidv7(),
          email: z.email(),
          homepage: z.url(),
          ip: z.ipv4(),
          phone: z.e164(),
          createdAt: z.iso.datetime(),
          birthDate: z.iso.date(),
          count: z.int().min(0),
          checkedCount: z.number().check(z.int()),
          page: z.coerce.number().int().positive(),
          tags: z.array(z.string()).min(1),
        });
      `,
    },
    {
      filename: "src/loose.ts",
      code: `
        import { z } from "zod";
        const Base = z.looseObject({ id: z.string() });
        export const Extended = Base.extend({ name: z.string({ error: "Required" }) });
      `,
    },
    {
      filename: "src/legacy.ts",
      code: `
        import { z } from "zod/v3";
        export const TagsSchema = z.object({ email: z.string().email(), tags: z.array(z.string()).nonempty() }).strict();
      `,
    },
    {
      filename: "src/non-zod.ts",
      code: `
        const builder = { string: () => ({ email: () => 1 }), number: () => ({ int: () => 1 }), strict: () => 1, merge: () => 1 };
        export const value = builder.string().email() + builder.number().int() + builder.strict() + builder.merge();
      `,
    },
    {
      filename: "src/user.test.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.object({ id: z.string().uuid(), count: z.number().int() }).strict();
      `,
    },
  ],
  invalid: [
    { name: "fixes a shape whose field is named after a format", code: "import { z } from \"zod\"; const SHAPE = { email: z.string().email() }; export const User = z.object({ email: SHAPE.email });", output: "import { z } from \"zod\"; const SHAPE = { email: z.email() }; export const User = z.object({ email: SHAPE.email });", errors: [{ messageId: "deprecatedFormat" }] },
    { name: "leaves a format that needs a string schema: array", code: "import { z } from \"zod\"; const L: z.ZodString[] = [z.string().email()];", output: null, errors: [{ messageId: "deprecatedFormat" }] },
    { name: "leaves a format that needs a string schema: map", code: "import { z } from \"zod\"; const L = new Map([[\"email\", z.string().email()]]);", output: null, errors: [{ messageId: "deprecatedFormat" }] },
    { name: "leaves a format that needs a string schema: member", code: "import { z } from \"zod\"; const F = { u: z.string().url() }; need(F.u);", output: null, errors: [{ messageId: "deprecatedFormat" }] },
    { name: "leaves a format that needs a string schema: spread", code: "import { z } from \"zod\"; const BASE = { u: z.string().url() }; const G: Record<string, z.ZodString> = { ...BASE };", output: null, errors: [{ messageId: "deprecatedFormat" }] },
    { name: "leaves a format that needs a string schema: field", code: "import { z } from \"zod\"; class A { u: z.ZodString = z.string().url(); }", output: null, errors: [{ messageId: "deprecatedFormat" }] },
    { name: "leaves a format that needs a string schema: assignment", code: "import { z } from \"zod\"; let f: Parts; f = { u: z.string().url() };", output: null, errors: [{ messageId: "deprecatedFormat" }] },
    { name: "leaves a format that needs a string schema: default", code: "import { z } from \"zod\"; function f(s: z.ZodString = z.string().url()) { s.parse(\"\"); }", output: null, errors: [{ messageId: "deprecatedFormat" }] },
    { name: "leaves a format that needs a string schema: conditional", code: "import { z } from \"zod\"; const f = (c: boolean): Parts => (c ? { u: z.string().url() } : {});", output: null, errors: [{ messageId: "deprecatedFormat" }] },
    { name: "fixes a format in a union of schemas", code: "import { z } from \"zod\"; export const Id = z.union([z.string().email(), z.number()]);", output: "import { z } from \"zod\"; export const Id = z.union([z.email(), z.number()]);", errors: [{ messageId: "deprecatedFormat" }] },
    { name: "leaves a format that a typed object holds as a string schema", code: "import { z } from \"zod\"; const FIELDS: Record<string, z.ZodString> = { email: z.string().email() };", output: null, errors: [{ messageId: "deprecatedFormat" }] },
    { name: "leaves a format in an object passed to a function", code: "import { z } from \"zod\"; const BASE = { id: z.string().uuid() }; withString(BASE);", output: null, errors: [{ messageId: "deprecatedFormat" }] },
    { name: "fixes a format in an object that only builds a schema", code: "import { z } from \"zod\"; const SHAPE = { email: z.string().email() }; export const User = z.object(SHAPE);", output: "import { z } from \"zod\"; const SHAPE = { email: z.email() }; export const User = z.object(SHAPE);", errors: [{ messageId: "deprecatedFormat" }] },
    {
      code: "import { z } from \"zod\"; const Both = z.string().email().min(5).url();",
      output: null,
      errors: [{ messageId: "deprecatedFormat" }, { messageId: "deprecatedFormat" }],
    },
    {
      code: "import { z } from \"zod\"; const E = z.string().email(); const Both = E.url();",
      output: null,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      code: "import { z } from \"zod\"; const id = (): z.ZodString => z.string().uuid();",
      output: null,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      code: "import { z } from \"zod\"; const E = z.string().email(); register(E);",
      output: null,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      code: "import { z } from \"zod\"; const E = z.string().email() satisfies z.ZodString;",
      output: null,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      code: "import { z } from \"zod\"; var email = z.string().email(); var email = email.min(5);",
      output: "import { z } from \"zod\"; var email = z.email(); var email = email.min(5);",
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      code: 'import { z } from "zod"; const Both = z.string().email().url();',
      output: null,
      errors: [{ messageId: "deprecatedFormat" }, { messageId: "deprecatedFormat" }],
    },
    {
      code: "import { z } from \"zod\"; const Email = z.string().email({ error: \"Enter an email address\" });",
      output: null,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      code: "import { z } from \"zod\"; const Id: z.ZodString = z.string().uuid();",
      output: null,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      code: "import { z } from \"zod\"; register(z.string().email());",
      output: null,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      code: "import { z } from \"zod\"; const Items = z.array(z.string().uuid().min(3));",
      output: "import { z } from \"zod\"; const Items = z.array(z.uuid().min(3));",
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const EmailSchema = z.string().email();
      `,
      output: `
        import { z } from "zod";
        export const EmailSchema = z.email();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const IdSchema = z.string().uuid();
      `,
      output: `
        import { z } from "zod";
        export const IdSchema = z.uuid();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UrlSchema = z.string().url("invalid url");
      `,
      output: null,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const CreatedAtSchema = z.string().datetime({ offset: true });
      `,
      output: `
        import { z } from "zod";
        export const CreatedAtSchema = z.iso.datetime({ offset: true });
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const DateSchema = z.string().date().optional();
      `,
      output: `
        import { z } from "zod";
        export const DateSchema = z.iso.date().optional();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const TrimmedEmail = z.string().trim().email();
      `,
      output: null,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const CountSchema = z.number().int().min(0);
      `,
      output: `
        import { z } from "zod";
        export const CountSchema = z.number().check(z.int()).min(0);
      `,
      errors: [{ messageId: "deprecatedNumberInt" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z as schema } from "zod";
        export const CountSchema = schema.number().int("Use a whole number");
      `,
      output: `
        import { z as schema } from "zod";
        export const CountSchema = schema.number().check(schema.int("Use a whole number"));
      `,
      errors: [{ messageId: "deprecatedNumberInt" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const BoundedCountSchema = z.number().min(0).int();
      `,
      output: null,
      errors: [{ messageId: "deprecatedNumberInt" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.object({ id: z.uuid() }).strict();
      `,
      output: `
        import { z } from "zod";
        export const UserSchema = z.strictObject({ id: z.uuid() });
      `,
      errors: [{ messageId: "deprecatedObjectMethod" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.object({ id: z.uuid() }).passthrough();
      `,
      output: `
        import { z } from "zod";
        export const UserSchema = z.looseObject({ id: z.uuid() });
      `,
      errors: [{ messageId: "deprecatedObjectMethod" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        const Extra = z.object({ name: z.string() });
        export const UserSchema = z.object({ id: z.uuid() }).merge(Extra);
      `,
      output: null,
      errors: [{ messageId: "deprecatedObjectMethod" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const TagsSchema = z.array(z.string()).nonempty();
      `,
      output: `
        import { z } from "zod";
        export const TagsSchema = z.array(z.string()).min(1);
      `,
      errors: [{ messageId: "deprecatedNonempty" }],
    },
    ...[
      "(z.array(z.string()).nonempty)()",
      "(z.array(z.string()).nonempty)!()",
      "(z.string().nonempty)()",
      "(z.object({}).strict)()",
      "(z.object({})).strict()",
    ].map((schema) => ({
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const ValueSchema = ${schema};
      `,
      output: null,
      errors: [{ messageId: schema.includes("strict") ? "deprecatedObjectMethod" : "deprecatedNonempty" }],
    })),
    {
      filename: "src/mixed.ts",
      code: `
        import { z } from "zod";
        import { z as z3 } from "zod/v3";
        export const TagsSchema = z.array(z.string()).nonempty();
        export const OldTagsSchema = z3.array(z3.string().email()).nonempty();
      `,
      output: `
        import { z } from "zod";
        import { z as z3 } from "zod/v3";
        export const TagsSchema = z.array(z.string()).min(1);
        export const OldTagsSchema = z3.array(z3.string().email()).nonempty();
      `,
      errors: [{ messageId: "deprecatedNonempty" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const NameSchema = z.string().trim().nonempty("required");
      `,
      output: `
        import { z } from "zod";
        export const NameSchema = z.string().trim().min(1, "required");
      `,
      errors: [{ messageId: "deprecatedNonempty" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const NameSchema = z.string({ errorMap: () => ({ message: "bad" }) });
      `,
      output: null,
      errors: [{ messageId: "deprecatedErrorMap" }],
    },
    {
      filename: "src/network.ts",
      code: `
        import { z } from "zod";
        export const IpSchema = z.string().ipv4();
      `,
      output: `
        import { z } from "zod";
        export const IpSchema = z.ipv4();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/network.ts",
      code: `
        import { z } from "zod";
        export const CidrSchema = z.string().cidrv6().optional();
      `,
      output: `
        import { z } from "zod";
        export const CidrSchema = z.cidrv6().optional();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/ids.ts",
      code: `
        import { z } from "zod";
        export const IdSchema = z.string().uuidv7();
      `,
      output: `
        import { z } from "zod";
        export const IdSchema = z.uuidv7();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/contact.ts",
      code: `
        import { z } from "zod";
        export const PhoneSchema = z.string().e164();
      `,
      output: `
        import { z } from "zod";
        export const PhoneSchema = z.e164();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/tokens.ts",
      code: `
        import { z } from "zod";
        export const EmojiSchema = z.string().emoji();
      `,
      output: `
        import { z } from "zod";
        export const EmojiSchema = z.emoji();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/tokens.ts",
      code: `
        import { z } from "zod";
        export const KsuidSchema = z.string().ksuid();
      `,
      output: `
        import { z } from "zod";
        export const KsuidSchema = z.ksuid();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/network.ts",
      code: `
        import { z } from "zod";
        export const MacSchema = z.string().mac();
      `,
      output: `
        import { z } from "zod";
        export const MacSchema = z.mac();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
  ],
});
