import rule from "../../src/rules/no-deprecated-zod-v3-api.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-deprecated-zod-v3-api", rule, {
  valid: [
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.strictObject({
          id: z.uuid(),
          email: z.email(),
          homepage: z.url(),
          createdAt: z.iso.datetime(),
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
        const builder = { string: () => ({ email: () => 1 }), strict: () => 1, merge: () => 1 };
        export const value = builder.string().email() + builder.strict() + builder.merge();
      `,
    },
    {
      filename: "src/user.test.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.object({ id: z.string().uuid() }).strict();
      `,
    },
  ],
  invalid: [
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const EmailSchema = z.string().email();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const IdSchema = z.string().uuid();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UrlSchema = z.string().url();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const CreatedAtSchema = z.string().datetime();
      `,
      errors: [{ messageId: "deprecatedFormat" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.object({ id: z.uuid() }).strict();
      `,
      errors: [{ messageId: "deprecatedObjectMethod" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const UserSchema = z.object({ id: z.uuid() }).passthrough();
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
      errors: [{ messageId: "deprecatedObjectMethod" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const TagsSchema = z.array(z.string()).nonempty();
      `,
      errors: [{ messageId: "deprecatedNonempty" }],
    },
    {
      filename: "src/user.ts",
      code: `
        import { z } from "zod";
        export const NameSchema = z.string({ errorMap: () => ({ message: "bad" }) });
      `,
      errors: [{ messageId: "deprecatedErrorMap" }],
    },
  ],
});
