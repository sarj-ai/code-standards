// vitest: shared-module-graph
import rule from "../../src/rules/require-zod-form-validation.js";
import { ruleTester } from "./_tester.js";

const REQUIRE_ZOD_FORM_VALIDATION_DOCUMENTATION = {
  summary: "Require Zod validation (`Schema.parse(...)` / `Schema.safeParse(...)`) when reading values out of a `FormData` object.",
  rationale: "FormData values are untrusted strings or files and need runtime validation before use.",
  remediation: "Read the value inside a Zod schema's `parse` or `safeParse` input.",
  category: "security",
  limitations: [
    "Tests are excluded; imported schema-shaped names are trusted when their implementation is outside the linted file.",
    "Delayed raw-value use is accepted only after an unconditional successful parse in the same block; safeParse remains valid when the raw binding has no unvalidated consumer.",
    "An enclosing parse does not validate an earlier call or deferred callback that consumes its input. Direct object/array construction, unshadowed Object.fromEntries and native Number/String/Boolean coercion remain supported; arbitrary preprocessing needs an explicitly reviewed boundary.",
  ],
  examples: [
    { id: "validated-form-value", title: "Validate the form value", outcome: "no-match", files: [{ path: "src/action.ts", source: "const input = UserSchema.parse({ name: formData.get('name') });" }], focusPath: "src/action.ts", expectedCount: 0, public: true },
    { id: "raw-form-value", title: "Do not use a raw form value", outcome: "match", files: [{ path: "src/action.ts", source: "const name = formData.get('name');" }], focusPath: "src/action.ts", expectedCount: 1, public: true },
  ],
} as const;

const RULE_TESTER = ruleTester();

RULE_TESTER.run("require-zod-form-validation", rule, {
  valid: [
    { name: "native numeric coercion is validated after preprocessing", code: "UserSchema.parse({ count: Number(formData.get('count')) });" },
    { name: "native string coercion is validated after preprocessing", code: "UserSchema.parse({ name: String(formData.get('name')) });" },
    { name: "accepts the documented validated value", code: REQUIRE_ZOD_FORM_VALIDATION_DOCUMENTATION.examples[0].files[0].source },
    {
      name: "ignores FormData reads in test files",
      code: "async function t(request) { const formData = await request.formData(); expect(formData.get('a')).toBe('1'); }",
      filename: "/repo/packages/x/__tests__/dom/data-browser-router-test.tsx",
    },
    {
      name: "accepts inline parse with a Z-prefixed schema",
      code: "const name = ZUser.parse({ name: formData.get('name') });",
    },
    {
      name: "accepts inline safeParse",
      code: "const name = ZUser.safeParse({ name: formData.get('name') });",
    },
    {
      name: "accepts inline async parse methods",
      code: "const a = await ZUser.parseAsync(formData.get('a')); const b = await ZUser.safeParseAsync(formData.get('b')); const c = await ZUser.spa(formData.get('c'));",
    },
    {
      name: "accepts Zod v4 standalone parse and safeParse functions",
      code: "import { parse, safeParse } from 'zod/v4'; const a = parse(UserSchema, { name: formData.get('a') }); const b = safeParse(UserSchema, { name: formData.get('b') });",
    },
    {
      name: "accepts a Schema-suffixed receiver",
      code: "const name = userSchema.parse({ name: formData.get('name') });",
    },
    {
      name: "accepts a z builder chain",
      code: "const name = z.object({ name: z.string() }).parse({ name: formData.get('name') });",
    },
    {
      name: "accepts a nested read under parse",
      code: "const result = ZUser.parse({ inner: { name: formData.get('name') } });",
    },
    {
      name: "ignores get calls on non-form sources",
      code: "const name = req.body.get('name');",
    },
    {
      name: "does not infer FormData solely from a shadowed local name",
      code: "const formData = new Map(); const name = formData.get('name');",
    },
    {
      name: "ignores other FormData methods",
      code: "for (const key of formData.keys()) {}",
    },
    {
      name: "accepts a read nested in an argument under parse",
      code: "ZForm.parse(Object.fromEntries([['name', formData.get('name')]]));",
    },
    {
      name: "recognizes a binding initialized by an awaited formData call",
      code: "async function f(req) { const fd = await req.formData(); return ZUser.parse({ name: fd.get('name') }); }",
    },
    {
      name: "accepts a binding validated by safeParse later",
      code: "const tokenRaw = formData.get('t');\nconst parsedForm = SubmitFormDataSchema.safeParse({ t: typeof tokenRaw === 'string' ? tokenRaw : undefined });",
    },
    {
      name: "accepts a binding validated several statements later",
      code: "const emailRaw = formData.get('email');\ntrace('submit', { present: emailRaw !== null });\nconst parsed = ZSignup.parse({ email: emailRaw });",
    },
    {
      name: "tracks a type-asserted binding that is validated later",
      code: "const emailRaw = formData.get('email') as string;\nconst parsed = ZSignup.parse({ email: emailRaw });",
    },
    {
      name: "tracks a non-null asserted binding that is validated later",
      code: "const emailRaw = formData.get('email')!;\nconst parsed = ZSignup.parse({ email: emailRaw });",
    },
    {
      name: "accepts a File binding narrowed with instanceof",
      code: "const file = formData.get('file');\nif (!(file instanceof File)) { throw new Error('bad'); }\nawait upload(file);",
    },
    {
      name: "accepts an inline File narrowing",
      code: "if (formData.get('file') instanceof File) { ok(); }",
    },
    {
      name: "accepts a Blob binding narrowed with instanceof",
      code: "const blob = formData.get('blob');\nif (blob instanceof Blob) { await upload(blob); }",
    },
    {
      name: "accepts validated direct awaited formData().get() chain",
      code: "async function f(req: Request) { return UserSchema.parse({ name: (await req.formData()).get('name') }); }",
    },
    {
      name: "accepts direct awaited formData().get() validated via later binding",
      code: "async function f(req: Request) { const name = (await req.formData()).get('name'); return UserSchema.parse({ name }); }",
    },
  ],
  invalid: [
    { name: "shadowed coercion can consume before validation", code: "function submit(Number) { UserSchema.parse(Number(formData.get('count'))); }", errors: [{ messageId: "missingZodValidation" }] },
    { name: "sink runs before enclosing validation", code: "UserSchema.parse(send(formData.get('name')));", errors: [{ messageId: "missingZodValidation" }] },
    { name: "delayed raw binding is consumed before enclosing parse", code: "const raw = formData.get('name'); UserSchema.parse(send(raw));", errors: [{ messageId: "missingZodValidation" }] },
    { name: "reports the documented raw value", code: REQUIRE_ZOD_FORM_VALIDATION_DOCUMENTATION.examples[1].files[0].source, errors: [{ messageId: "missingZodValidation" }] },
    {
      name: "reports a production action read",
      code: "export async function action(request) { const formData = await request.formData(); return save(formData.get('name')); }",
      filename: "/repo/src/app/actions.ts",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "reports a bare FormData read (own filename: the documented example repeats this code)",
      filename: "src/bare.ts",
      code: "const name = formData.get('name');",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "reports an unvalidated FormData getAll read",
      code: "const tags = formData.getAll('tags'); save(tags);",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not let one positive File branch excuse a later raw use",
      code: "const file = formData.get('file');\nif (file instanceof File) { await upload(file); }\nlog(file);",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "reports a read inside an unrelated call",
      code: "console.log(formData.get('name'));",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not mistake JSON.parse for Zod validation",
      code: "const name = JSON.parse(formData.get('name'));",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not mistake Date.parse for Zod validation",
      code: "const ts = Date.parse(formData.get('createdAt'));",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "reports an unvalidated binding initialized by formData",
      code: "async function f(req) { const fd = await req.formData(); return fd.get('name'); }",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "reports each unvalidated read",
      code: "const a = formData.get('a'); const b = formData.get('b');",
      errors: [
        { messageId: "missingZodValidation" },
        { messageId: "missingZodValidation" },
      ],
    },
    {
      name: "does not treat an ordinary binding use as validation",
      code: "const tokenRaw = formData.get('t');\nawait redeem(tokenRaw);",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not treat JSON.parse on a binding as validation",
      code: "const raw = formData.get('payload');\nconst data = JSON.parse(String(raw));",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not treat unrelated instanceof narrowing as validation",
      code: "const value = formData.get('value');\nif (value instanceof URL) { use(value); }",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not trust a conditional later parse",
      code: "const value = formData.get('value');\nif (flag) UserSchema.parse(value);\nreturn sink(value);",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not trust an ordinary object named Schema",
      code: "const FakeSchema = { parse: (value: unknown) => value };\nreturn FakeSchema.parse(formData.get('value'));",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not allow raw use before a later parse",
      code: "const value = formData.get('value');\nsink(value);\nUserSchema.parse(value);",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not trust a short-circuited parse",
      code: "const value = formData.get('value');\nflag && UserSchema.parse(value);\nsink(value);",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not treat unchecked safeParse as successful validation",
      code: "const value = formData.get('value');\nUserSchema.safeParse(value);\nsink(value);",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "does not treat an unawaited async parse as successful validation",
      code: "const value = formData.get('value');\nUserSchema.parseAsync(value);\nsink(value);",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "reports unvalidated direct awaited formData().get() chain",
      code: "async function f(req: Request) { return save((await req.formData()).get('name')); }",
      errors: [{ messageId: "missingZodValidation" }],
    },
    {
      name: "reports unvalidated computed awaited formData().getAll() chain",
      code: "async function f(req: Request) { return save((await req['formData']())['getAll']('tags')); }",
      errors: [{ messageId: "missingZodValidation" }],
    },
  ],
});

RULE_TESTER.run("require-zod-form-validation documented examples", rule, {
  valid: [
    { name: "raw-form-value-dynamic-member: Unknown member access does not establish API identity", filename: "src/action.ts", code: "const name = formData[auditDynamicMember]('name');" },
  ],
  invalid: [
    { name: "raw-form-value-static-member: Static member access preserves the rule outcome", filename: "src/action.ts", code: "const name = formData[\"get\"]('name');", errors: [{ messageId: "missingZodValidation" }] },
  ],
});
