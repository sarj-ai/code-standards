// vitest: shared-module-graph
import rule from "../../src/rules/no-inline-zod-refinement.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-inline-zod-refinement", rule, {
  valid: [
    "import { z } from 'zod';\nconst NonBlankStringSchema = z.string().regex(/\\S/u);\nconst JobSchema = z.object({ label: NonBlankStringSchema });\n",
    { name: "module-level ordering refinement", code: "import { z } from 'zod'; const WindowSchema = z.object({ start: z.int(), end: z.int() }).refine((window) => window.start <= window.end);" },
    { name: "declarative Zod 4 check", code: "import { z } from 'zod/v4'; const S = z.array(z.string().check(z.minLength(1)));" },
    { name: "function-local context", code: "import { z } from 'zod'; function schema(blocked: string) { return z.object({ label: z.string().refine(label => label !== blocked) }); }" },
    { name: "schema shadowing", code: "import { z } from 'zod'; function schema(z) { return z.object({ label: z.string().refine(check) }); }" },
  ],
  invalid: [
    { code: "import { z } from 'zod';\nconst JobSchema = z.object({ label: z.string().refine((label) => label.trim().length > 0) });\n", errors: [{"messageId":"inlineRefinement"}] },
    { name: "Zod 4 inline check", code: "import { z as zz } from 'zod/v4'; const S = zz.array(zz.string().check(zz.refine(checkLabel)));", errors: [{ messageId: "inlineRefinement" }] },
    { name: "Zod 3 issue sink", code: "import * as Z from 'zod/v3'; const S = Z.object({ window: Z.object({ start: Z.number(), end: Z.number() }).superRefine((window, context) => { if (window.start > window.end) context.addIssue({ code: 'custom' }); }) });", errors: [{ messageId: "inlineRefinement" }] },
    { name: "one finding per chain", code: "import { array, string } from 'zod'; const S = array(string().refine(isPresent).refine(isValid));", errors: [{ messageId: "inlineRefinement" }] },
    { name: "extend and safeExtend inline field refinement", code: "import { z } from 'zod/v4'; const Base = z.strictObject({ id: z.uuid() }); const A = Base.extend({ label: z.string().refine((v) => v.trim().length > 0) }); const B = Base.safeExtend({ code: z.string().check(z.superRefine(checkCode)) });", errors: [{ messageId: "inlineRefinement" }, { messageId: "inlineRefinement" }] },
    { name: "set, record, partialRecord, and map inline refinement", code: "import { z } from 'zod/v4'; const A = z.set(z.string().refine(isValid)); const B = z.record(z.string(), z.string().refine(isValid)); const C = z.partialRecord(z.enum(['a', 'b']), z.string().refine(isValid)); const D = z.map(z.string(), z.string().refine(isValid));", errors: [{ messageId: "inlineRefinement" }, { messageId: "inlineRefinement" }, { messageId: "inlineRefinement" }, { messageId: "inlineRefinement" }] },
    { name: "looseRecord and standalone optional wrapper inline refinement", code: "import { z } from 'zod/v4'; const A = z.looseRecord(z.string(), z.string().refine(isValid)); const B = z.object({ label: z.optional(z.string().refine(isValid)) });", errors: [{ messageId: "inlineRefinement" }, { messageId: "inlineRefinement" }] },
  ],
});
