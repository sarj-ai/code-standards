import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-restated-extended-schema-type.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const BASE = "const UserSchema: z.ZodObject<{ id: z.ZodString; name: z.ZodString }> = z.object({ id: z.string(), name: z.string() });";
const EXTENDED = "export const MemberSchema: z.ZodObject<{ id: z.ZodString; name: z.ZodString; teamId: z.ZodString }> = UserSchema.extend({ teamId: z.string() });";
const SOURCE = `import { z } from "zod"; ${BASE} ${EXTENDED}`;

const restated = (base = "UserSchema", method = "extend") => [{ messageId: "restatedFields", data: { base, method, missing: "" } }];
const missing = (fields: string) => [{ messageId: "missingFields", data: { base: "UserSchema", method: "extend", missing: fields } }];

ruleTester().run("no-restated-extended-schema-type", rule, {
  valid: [
    { name: "derives the type from the base shape", code: SOURCE.replace("{ id: z.ZodString; name: z.ZodString; teamId: z.ZodString }", "z.core.util.Extend<typeof UserSchema.shape, { teamId: z.ZodString }>") },
    { name: "infers the type without an annotation", code: SOURCE.replace(/: z\.ZodObject<\{[^}]*teamId[^}]*\}>/u, "") },
    { name: "needs a literal base annotation to compare with", code: SOURCE.replace(": z.ZodObject<{ id: z.ZodString; name: z.ZodString }>", "") },
    { name: "does not read a base from another module", code: `import { z } from "zod"; import { UserSchema } from "./user.js"; ${EXTENDED}` },
    { name: "keeps a field that has another type", code: SOURCE.replace("{ id: z.ZodString; name: z.ZodString; teamId", "{ id: z.ZodString; name: z.ZodType<string>; teamId") },
    { name: "ignores one repeated field", code: SOURCE.replaceAll("name: z.ZodString; teamId", "teamId").replace("; name: z.ZodString }", " }").replace(", name: z.string()", "") },
    { name: "does not count replaced fields", code: SOURCE.replace("extend({ teamId: z.string() })", "extend({ name: z.string(), teamId: z.string() })") },
    { name: "cannot see the fields of a spread", code: SOURCE.replace("extend({ teamId", "extend({ ...shape, teamId") },
    { name: "cannot see the fields of a shape variable", code: SOURCE.replace("extend({ teamId: z.string() })", "extend(teamShape)") },
    { name: "skips a computed field name", code: SOURCE.replace("extend({ teamId", "extend({ [key]") },
    { name: "skips picked and omitted fields", code: SOURCE.replace("extend({ teamId: z.string() })", "omit({ name: true })") },
    { name: "skips a chain after the extension", code: SOURCE.replace("z.string() });", "z.string() }).strict();").replace("teamId: z.ZodString }>", "teamId: z.ZodString }, z.core.$strict>") },
    { name: "skips an explicit object mode", code: SOURCE.replace("teamId: z.ZodString }>", "teamId: z.ZodString }, z.core.$loose>") },
    { name: "skips an optional member", code: SOURCE.replace("teamId: z.ZodString }", "teamId?: z.ZodString }") },
    { name: "skips schemas built inside a function", code: `import { z } from "zod"; ${BASE} function build() { ${EXTENDED.replace("export ", "")} return MemberSchema; }` },
    { name: "skips a reassigned base", code: SOURCE.replace("const UserSchema", "let UserSchema") },
    { name: "skips an annotation with a comment", code: SOURCE.replace("{ id: z.ZodString; name: z.ZodString; teamId", "{ /* pinned for v1 clients */ id: z.ZodString; name: z.ZodString; teamId") },
    { name: "skips other libraries", code: SOURCE.replace('from "zod"', 'from "./schemas.js"') },
    { name: "skips Zod 3", code: SOURCE.replace('from "zod"', 'from "zod/v3"') },
    { name: "skips generated files", code: SOURCE, filename: "src/generated/user.ts" },
  ],
  invalid: [
    { name: "reports the repeated base fields", code: SOURCE, errors: restated() },
    { name: "reports safeExtend", code: SOURCE.replace(".extend(", ".safeExtend("), errors: restated("UserSchema", "safeExtend") },
    { name: "reports an unexported schema and a namespace import", code: SOURCE.replace("{ z }", "* as z").replace("export ", ""), errors: restated() },
    { name: "ignores order, layout and quotes", code: SOURCE.replace("{ id: z.ZodString; name: z.ZodString; teamId: z.ZodString }", '{\n  teamId: z.ZodString,\n  "name": z.ZodString,\n  id: z\n    .ZodString,\n}'), errors: restated() },
    { name: "compares the fields that are not replaced", code: SOURCE.replaceAll("id: z.ZodString; name: z.ZodString", "id: z.ZodString; name: z.ZodString; role: z.ZodString").replace("extend({ teamId", "extend({ role: z.literal(\"owner\"), teamId"), errors: restated() },
    { name: "names a base field that the type lacks", code: SOURCE.replace("name: z.ZodString }> = z.object({", "name: z.ZodString; email: z.ZodString }> = z.object({ email: z.string(),"), errors: missing("`email`") },
    {
      name: "reports each step of a chain of extensions",
      code: `${SOURCE} export const OwnerSchema: z.ZodObject<{ id: z.ZodString; name: z.ZodString; teamId: z.ZodString; since: z.ZodString }> = MemberSchema.extend({ since: z.string() });`,
      errors: [...restated(), ...restated("MemberSchema")],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-restated-extended-schema-type"])).resolves.toBeGreaterThan(0);
});
