// vitest: shared-module-graph
import rule from "../../src/rules/require-request-schema-length-bounds.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("require-request-schema-length-bounds", rule, {
  valid: [
    "import { z } from 'zod';\nexport const CreateProjectRequestSchema = z.strictObject({ name: z.string().min(1).max(120), tags: z.array(z.string().max(32)).max(20) });\n",
    {
      name: "fixed-format and named schemas",
      code: "import { z } from 'zod'; export const InviteInputSchema = z.object({ id: z.uuid(), email: z.email(), role: z.enum(['admin', 'member']), orgId: OrgIdSchema, createdAt: z.iso.datetime(), code: z.string().length(6) });",
    },
    {
      name: "response and error body schemas are excluded",
      code: "import { z } from 'zod'; export const ProjectResponseSchema = z.object({ name: z.string(), items: z.array(z.string()) }); export const ApiErrorBodySchema = z.object({ message: z.string() });",
    },
    {
      name: "internal domain model and generic CLI CommandSchema excluded",
      code: "import { z } from 'zod'; export const ProjectRecordSchema = z.object({ title: z.string(), labels: z.array(z.string()) }); export const CommandSchema = z.object({ summary: z.string(), options: z.array(z.string()) });",
    },
    {
      name: "test file excluded",
      filename: "tests/schema.test.ts",
      code: "import { z } from 'zod'; export const CreateRequestSchema = z.object({ name: z.string() });",
    },
  ],
  invalid: [
    {
      name: "unbounded string and array in RequestSchema",
      code: "import { z } from 'zod';\nexport const CreateProjectRequestSchema = z.strictObject({ name: z.string().min(1), tags: z.array(z.string().max(32)) });\n",
      errors: [{ messageId: "unboundedString" }, { messageId: "unboundedArray" }],
    },
    {
      name: "unbounded string in InputSchema and QuerySchema",
      code: "import { z } from 'zod'; export const SearchQuerySchema = z.object({ q: z.string().optional() }); export const UpdateInputSchema = z.object({ ids: z.string().max(36).array() });",
      errors: [{ messageId: "unboundedString" }, { messageId: "unboundedArray" }],
    },
    {
      name: "zValidator request schema",
      code: "import { z } from 'zod'; const Body = z.object({ title: z.string() }); app.post('/items', zValidator('json', Body), handler);",
      errors: [{ messageId: "unboundedString" }],
    },
    {
      name: "inline parse in route file",
      filename: "src/app/api/items/route.ts",
      code: "import { z } from 'zod'; export async function POST(req: Request) { const data = z.object({ note: z.string() }).parse(await req.json()); return data; }",
      errors: [{ messageId: "unboundedString" }],
    },
    {
      name: "inline parse in server action file",
      filename: "src/actions/items.ts",
      code: "'use server';\nimport { z } from 'zod'; export async function save(raw: unknown) { return z.object({ items: z.array(z.string().max(10)) }).safeParse(raw); }",
      errors: [{ messageId: "unboundedArray" }],
    },
  ],
});
