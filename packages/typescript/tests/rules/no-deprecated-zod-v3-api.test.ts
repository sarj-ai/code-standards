import { expect, expectTypeOf, test } from "vitest";
import { z } from "zod";
import rule from "../../src/rules/no-deprecated-zod-v3-api.js";
import { ruleTester } from "./_tester.js";

test("native checks preserve concrete schema types and error dispatch", () => {
  const error = (issue: { input: unknown }) => typeof issue.input === "number" ? `Integer expected: ${issue.input.toFixed(1)}` : "Wrong type";
  const original = z.object({ n: z.number().int({ error }), id: z.string().uuid().uuidv4() }).strict();
  const migrated = z.strictObject({ n: z.number().check(z.int({ error })), id: z.string().check(z.uuid()).uuidv4() });
  expectTypeOf(migrated.shape.n).toEqualTypeOf<typeof original.shape.n>();
  expectTypeOf(migrated.shape.id).toEqualTypeOf<typeof original.shape.id>();
  const fallback: typeof migrated.shape.n = z.number().int("Invalid");
  expect(fallback.safeParse(2).success).toBe(true);
  const perParseError = { error: (issue: { inst?: object }) => issue.inst instanceof z.ZodNumberFormat ? "format" : "base" };
  for (const input of [null, {}, { n: null, id: "" }, { n: 1.5, id: "bad" }, { n: 2, id: "00000000-0000-4000-8000-000000000001" }]) {
    const before = original.safeParse(input, perParseError);
    const after = migrated.safeParse(input, perParseError);
    expect(after.success).toBe(before.success);
    if (before.success && after.success) expect(after.data).toEqual(before.data);
    if (!before.success && !after.success) expect(after.error.issues).toEqual(before.error.issues);
  }
  expect(migrated.shape.n.constructor).toBe(original.shape.n.constructor);
  expect(z.toJSONSchema(migrated)).toEqual(z.toJSONSchema(original));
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
    {
      filename: "src/user.ts",
      code: `import { z } from "zod"; const Schema = z.object({ n: z.number().int() }).strict(); const fallback: typeof Schema.shape.n = z.number().int("Invalid");`,
      output: `import { z } from "zod"; const Schema = z.strictObject({ n: z.number().check(z.int()) }); const fallback: typeof Schema.shape.n = z.number().check(z.int("Invalid"));`,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedNumberInt" },
        { messageId: "deprecatedNumberInt" },
      ],
    },
    {
      filename: "src/user.ts",
      code: `import { z } from "zod"; const Schema = (z.number().int)();`,
      output: null,
      errors: [{ messageId: "deprecatedNumberInt" }],
    },
    {
      filename: "src/user.ts",
      code: `import { z } from "zod"; const Schema = z.object({ a: (z as typeof z).number().int(), b: (z satisfies typeof z).number().int().min(1), c: (z!).number().int() }).strict();`,
      output: `import { z } from "zod"; const Schema = z.strictObject({ a: (z as typeof z).number().int(), b: (z satisfies typeof z).number().int().min(1), c: (z!).number().int() });`,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedNumberInt" },
        { messageId: "deprecatedNumberInt" },
        { messageId: "deprecatedNumberInt" },
      ],
    },
    {
      filename: "src/legacy.ts",
      code: `import { z } from "zod/v3"; export const Schema = z.object({ count: z.number().int(), email: z.string().email() }).strict();`,
      output: null,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedNumberInt" },
        { messageId: "deprecatedFormat" },
      ],
    },
    {
      filename: "src/current.ts",
      code: `import { z } from "zod/v4"; export const Schema = z.object({ count: z.number().int() }).strict();`,
      output: `import { z } from "zod/v4"; export const Schema = z.strictObject({ count: z.number().check(z.int()) });`,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedNumberInt" },
      ],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const EmailSchema = z.string().email();
      `,
      output: `
        import { z } from "zod";
        export const EmailSchema = z.string().check(z.email());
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
        export const IdSchema = z.string().check(z.uuid());
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UrlSchema = z.string().url("invalid url");
      `,
      output: `
        import { z } from "zod";
        export const UrlSchema = z.string().check(z.url("invalid url"));
      `,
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
        export const CreatedAtSchema = z.string().check(z.iso.datetime({ offset: true }));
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
        export const DateSchema = z.string().check(z.iso.date()).optional();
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
        export const UserSchema = z.object({
          // Preserve this field's documentation.
          id: z.uuid(),
          rating: z.number().int().min(1).max(5),
          count: z.number().int(),
        }).strict();
      `,
      output: `
        import { z } from "zod";
        export const UserSchema = z.strictObject({
          // Preserve this field's documentation.
          id: z.uuid(),
          rating: z.number().check(z.int()).min(1).max(5),
          count: z.number().check(z.int()),
        });
      `,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedNumberInt" },
        { messageId: "deprecatedNumberInt" },
      ],
    },
    {
      filename: "src/user.ts",
      code: `import { z } from "zod"; const Schema = z.object({ id: z.string().uuid().uuidv4() }).strict();`,
      output: `import { z } from "zod"; const Schema = z.strictObject({ id: z.string().uuid().uuidv4() });`,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedFormat" },
        { messageId: "deprecatedFormat" },
      ],
    },
    {
      filename: "src/user.ts",
      code: `import { z } from "zod"; const Schema = z.object({ id: (z.object({})).strict() }).strict();`,
      output: `import { z } from "zod"; const Schema = z.strictObject({ id: (z.object({})).strict() });`,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedObjectMethod" },
      ],
    },
    {
      filename: "src/user.ts",
      code: `import { z } from "zod"; const Schema = z.object({ id: z.string().uuid(), count: z.number().int() }).strict();`,
      output: `import { z } from "zod"; const Schema = z.strictObject({ id: z.string().uuid(), count: z.number().int() });`,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedFormat" },
        { messageId: "deprecatedNumberInt" },
      ],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.object({
          email: z.string().trim().email(),
          rating: z.number().int(),
        }).strict();
      `,
      output: `
        import { z } from "zod";
        export const UserSchema = z.strictObject({
          email: z.string().trim().email(),
          rating: z.number().check(z.int()),
        });
      `,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedFormat" },
        { messageId: "deprecatedNumberInt" },
      ],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.object({
          name: z.string().nonempty({ error: () => z.string().uuid().safeParse('x').success ? 'a' : 'b' }),
        }).strict();
      `,
      output: `
        import { z } from "zod";
        export const UserSchema = z.strictObject({
          name: z.string().nonempty({ error: () => z.string().uuid().safeParse('x').success ? 'a' : 'b' }),
        });
      `,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedNonempty" },
        { messageId: "deprecatedFormat" },
      ],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.object({
          count: z.number().int({ error: issue => 'Expected integer, got ' + issue.input.toFixed(1) }),
          label: z.string().email('Invalid email'),
          rating: z.number().int(),
        }).strict();
      `,
      output: `
        import { z } from "zod";
        export const UserSchema = z.strictObject({
          count: z.number().int({ error: issue => 'Expected integer, got ' + issue.input.toFixed(1) }),
          label: z.string().email('Invalid email'),
          rating: z.number().int(),
        });
      `,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedNumberInt" },
        { messageId: "deprecatedFormat" },
        { messageId: "deprecatedNumberInt" },
      ],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.object({
          // eslint-disable-next-line @sarj/no-deprecated-zod-v3-api -- keep this nested call
          count: z.number().int(),
          rating: z.number().int(),
        }).strict();
      `,
      output: `
        import { z } from "zod";
        export const UserSchema = z.strictObject({
          // eslint-disable-next-line @sarj/no-deprecated-zod-v3-api -- keep this nested call
          count: z.number().int(),
          rating: z.number().int(),
        });
      `,
      errors: [
        { messageId: "deprecatedObjectMethod" },
        { messageId: "deprecatedNumberInt" },
        { messageId: "deprecatedNumberInt" },
      ],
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
      output: null,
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
        export const IpSchema = z.string().check(z.ipv4());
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
        export const CidrSchema = z.string().check(z.cidrv6()).optional();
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
        export const IdSchema = z.string().check(z.uuidv7());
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
        export const PhoneSchema = z.string().check(z.e164());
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
        export const EmojiSchema = z.string().check(z.emoji());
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
        export const KsuidSchema = z.string().check(z.ksuid());
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/network.ts",
      code: `
        import { z } from "zod";
        export const MacSchema = z.string().mac();
      `,
      output: null,
      errors: [{ messageId: "deprecatedFormat" }],
    },
  ],
});
