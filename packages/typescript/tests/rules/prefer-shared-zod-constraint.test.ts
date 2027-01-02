// vitest: shared-module-graph
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

import rule from "../../src/rules/prefer-shared-zod-constraint.js";
import { ruleTester } from "./_tester.js";

const root = mkdtempSync(join(tmpdir(), "prefer-shared-zod-constraint-"));

interface CrossCase {
  readonly title: string;
  readonly owner: string;
  readonly copy: string;
  readonly ownerPath?: string;
  readonly copyPath?: string;
  readonly packages?: readonly string[];
  readonly extraFiles?: readonly { readonly path: string; readonly source: string }[];
}

function write(filePath: string, source: string): string {
  const full = join(root, filePath);
  mkdirSync(dirname(full), { recursive: true });
  writeFileSync(full, source);
  return full;
}

function place(entry: CrossCase, folder: string) {
  for (const nested of ["", ...(entry.packages ?? [])]) {
    write(join(folder, nested, "package.json"), "{}");
  }
  for (const extra of entry.extraFiles ?? []) {
    write(join(folder, extra.path), `${extra.source}\n`);
  }
  write(join(folder, entry.ownerPath ?? "src/owner.ts"), `${entry.owner}\n`);
  return {
    name: entry.title,
    filename: join(root, folder, entry.copyPath ?? "src/copy.ts"),
    code: entry.copy,
  };
}

const singleFileValid = [
  {
    name: "reuses named module-level constrained schema",
    code: `
      import { z } from "zod";
      const UnitScoreSchema = z.number().min(0).max(1);
      export const MetricsSchema = z.object({
        a: UnitScoreSchema,
        b: UnitScoreSchema.optional(),
        c: UnitScoreSchema.nullable(),
      });
    `,
  },
  {
    name: "only two inline occurrences without a named schema",
    code: `
      import { z } from "zod";
      export const MetricsSchema = z.object({
        a: z.number().min(0).max(1),
        b: z.number().min(0).max(1),
      });
    `,
  },
  {
    name: "excludes stock non-empty string schemas owned by prefer-shared-nonempty-string-schema",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.string().min(1),
        b: z.string().min(1),
        c: z.string().min(1),
        d: z.string().trim().min(1),
        e: z.string().trim().min(1),
        f: z.string().trim().min(1),
        g: z.string().nonempty(),
        h: z.string().nonempty(),
        i: z.string().nonempty(),
        j: z.string().check(z.minLength(1)),
        k: z.string().check(z.minLength(1)),
        l: z.string().check(z.minLength(1)),
      });
    `,
  },
  {
    name: "excludes generic zero-arg numeric and string checks",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.int().nonnegative(),
        b: z.int().nonnegative(),
        c: z.int().nonnegative(),
        d: z.int().positive(),
        e: z.int().positive(),
        f: z.int().positive(),
        g: z.string().trim(),
        h: z.string().trim(),
        i: z.string().trim(),
      });
    `,
  },
  {
    name: "excludes stock integer lower bounds min(0), min(1), check(z.int()).nonnegative()",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.number().int().min(0),
        b: z.number().int().min(0),
        c: z.number().int().min(0),
        d: z.number().check(z.int()).nonnegative(),
        e: z.number().check(z.int()).nonnegative(),
        f: z.number().check(z.int()).nonnegative(),
        g: z.int().check(z.minimum(0)),
        h: z.int().check(z.minimum(0)),
        i: z.int().check(z.minimum(0)),
        j: z.int().min(1),
        k: z.int().min(1),
        l: z.int().min(1),
      });
    `,
  },
  {
    name: "excludes single generic max length without constant or custom message",
    code: `
      import { z } from "zod";
      export const S = z.object({
        title: z.string().max(200),
        summary: z.string().max(200),
        note: z.string().max(200),
      });
    `,
  },
  {
    name: "does not force bypass for generic numeric-bound named schema",
    code: `
      import { z } from "zod";
      const AudioUriInputSchema = z.string().trim().min(1).max(2000);
      export const S = z.object({
        audioUri: AudioUriInputSchema,
        note: z.string().trim().min(1).max(2000).optional(),
        text: z.string().trim().min(1).max(2000),
      });
    `,
  },
  {
    name: "excludes branded schemas owned by no-redeclared-zod-brand",
    code: `
      import { z } from "zod";
      export const A = z.string().regex(/^[a-f0-9]{64}$/u).brand<"DigestA">();
      export const B = z.object({
        x: z.string().regex(/^[a-f0-9]{64}$/u).brand<"DigestB">(),
        y: z.string().regex(/^[a-f0-9]{64}$/u).brand<"DigestB">(),
        z: z.string().regex(/^[a-f0-9]{64}$/u).brand<"DigestB">(),
      });
    `,
  },
  {
    name: "excludes stateful g/y regexes",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.string().regex(/^[a-f0-9]{64}$/gu),
        b: z.string().regex(/^[a-f0-9]{64}$/gu),
        c: z.string().regex(/^[a-f0-9]{64}$/gu),
      });
    `,
  },
  {
    name: "excludes local const holding stateful regex",
    code: `
      import { z } from "zod";
      const HEX = /^[a-f0-9]{64}$/gu;
      export const S = z.object({
        a: z.string().regex(HEX),
        b: z.string().regex(HEX),
        c: z.string().regex(HEX),
      });
    `,
  },
  {
    name: "excludes chains with dynamic refine or transform callbacks",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.string().min(1).max(64).transform((s) => s.toLowerCase()),
        b: z.string().min(1).max(64).transform((s) => s.toLowerCase()),
        c: z.string().min(1).max(64).transform((s) => s.toLowerCase()),
      });
    `,
  },
  {
    name: "excludes wrapper placed before a constraint method",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.string().optional().pipe(z.string()),
        b: z.string().optional().pipe(z.string()),
        c: z.string().optional().pipe(z.string()),
      });
    `,
  },
  {
    name: "does not treat optional top-level const as canonical base for bypass",
    code: `
      import { z } from "zod";
      const OptionalHashSchema = z.string().regex(/^[a-f0-9]{64}$/u).optional();
      export const S = z.object({
        opt: OptionalHashSchema,
        req: z.string().regex(/^[a-f0-9]{64}$/u),
      });
    `,
  },
  {
    name: "respects method order (trim before min differs from min before trim)",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.string().trim().min(1).max(100),
        b: z.string().trim().min(1).max(100),
        c: z.string().min(1).max(100).trim(),
        d: z.string().min(1).max(100).trim(),
      });
    `,
  },
  {
    name: "respects regex flags (/u differs from no flags)",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.string().regex(/^[a-f0-9]{64}$/u),
        b: z.string().regex(/^[a-f0-9]{64}$/u),
        c: z.string().regex(/^[a-f0-9]{64}$/),
        d: z.string().regex(/^[a-f0-9]{64}$/),
      });
    `,
  },
  {
    name: "excludes shadowed zod identifier",
    code: `
      import { z } from "zod";
      export function build(z: { number: () => { min: (n: number) => { max: (n: number) => unknown } } }) {
        return {
          a: z.number().min(0).max(1),
          b: z.number().min(0).max(1),
          c: z.number().min(0).max(1),
        };
      }
    `,
  },
  {
    name: "excludes mutated local constant object",
    code: `
      import { z } from "zod";
      const LIMITS = { min: 0, max: 10 };
      LIMITS.max = 20;
      export const S = z.object({
        a: z.number().max(LIMITS.max),
        b: z.number().max(LIMITS.max),
        c: z.number().max(LIMITS.max),
      });
    `,
  },
  {
    name: "excludes mutable let constant",
    code: `
      import { z } from "zod";
      let MAX_LEN = 100;
      MAX_LEN = 200;
      export const S = z.object({
        a: z.string().max(MAX_LEN),
        b: z.string().max(MAX_LEN),
        c: z.string().max(MAX_LEN),
      });
    `,
  },
  {
    name: "skips shadowed same-file schema name at bypass site",
    code: `
      import { z } from "zod";
      const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);
      export function run(HashSchema: string) {
        return { label: HashSchema, schema: z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/u) }) };
      }
    `,
  },
  {
    name: "skips same-file bypass when named schema is declared later at module scope (TDZ)",
    code: `
      import { z } from "zod";
      export const EarlySchema = z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/u) });
      export const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);
    `,
  },
  {
    name: "skips same-file bypass inside synchronous callback declared before named schema (TDZ)",
    code: `
      import { z } from "zod";
      export const EarlySchemas = ["a", "b"].map(() => z.string().regex(/^[a-f0-9]{64}$/u));
      export const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);
    `,
  },
  {
    name: "skips shadowed same-file schema inside class StaticBlock",
    code: `
      import { z } from "zod";
      const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);
      export class C {
        static {
          const HashSchema = "label";
          const s = z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/u) });
          void HashSchema;
          void s;
        }
      }
    `,
  },
  {
    name: "skips shadowed same-file schema via constructor TSParameterProperty",
    code: `
      import { z } from "zod";
      const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);
      export class C {
        constructor(private readonly HashSchema: string) {
          const s = z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/u) });
          void this.HashSchema;
          void s;
        }
      }
    `,
  },
  {
    name: "skips shadowed same-file schema via hoisted var inside function",
    code: `
      import { z } from "zod";
      const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);
      export function f(flag: boolean) {
        const s = z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/u) });
        if (flag) {
          var HashSchema = "x";
        }
        return { s, HashSchema };
      }
    `,
  },
  {
    name: "excludes stateful RegExp constructor and object-property regex",
    code: `
      import { z } from "zod";
      const RE = new RegExp("^[a-f0-9]{64}$", "g");
      const RX = { hex: /^[a-f0-9]{64}$/gu };
      export const S = z.object({
        a: z.string().regex(RE),
        b: z.string().regex(RE),
        c: z.string().regex(RE),
        d: z.string().regex(RX.hex),
        e: z.string().regex(RX.hex),
        f: z.string().regex(RX.hex),
      });
    `,
  },
  {
    name: "excludes Object.assign and destructuring mutations on local constants",
    code: `
      import { z } from "zod";
      const LIMITS = { min: 0, max: 10 };
      Object.assign(LIMITS, { max: 20 });
      const BOUNDS = { max: 10 };
      ({ max: BOUNDS.max } = { max: 30 });
      export const S = z.object({
        a: z.number().max(LIMITS.max),
        b: z.number().max(LIMITS.max),
        c: z.number().max(LIMITS.max),
        d: z.number().max(BOUNDS.max),
        e: z.number().max(BOUNDS.max),
        f: z.number().max(BOUNDS.max),
      });
    `,
  },
  {
    name: "excludes z.number().finite().min(0) stock lower bound",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.number().finite().min(0),
        b: z.number().finite().min(0),
        c: z.number().finite().min(0),
      });
    `,
  },
  {
    name: "excludes z.pipe(z.transform(...)) and z.check(z.refine(...))",
    code: `
      import { z } from "zod";
      const fn = (s: string) => s.trim();
      const pred = (s: string) => s.length > 0;
      export const S = z.object({
        a: z.string().pipe(z.transform(fn)),
        b: z.string().pipe(z.transform(fn)),
        c: z.string().pipe(z.transform(fn)),
        d: z.string().check(z.refine(pred)),
        e: z.string().check(z.refine(pred)),
        f: z.string().check(z.refine(pred)),
      });
    `,
  },
  {
    name: "skips test files and generated files",
    filename: join(root, "skip/src/metrics.test.ts"),
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.number().min(0).max(1),
        b: z.number().min(0).max(1),
        c: z.number().min(0).max(1),
      });
    `,
  },
  {
    name: "skips generated files",
    code: `
      // @generated
      import { z } from "zod";
      export const S = z.object({
        a: z.number().min(0).max(1),
        b: z.number().min(0).max(1),
        c: z.number().min(0).max(1),
      });
    `,
  },
];

const singleFileInvalid = [
  {
    name: "three inline bounded numeric schemas with trailing wrappers",
    code: `
      import { z } from "zod";
      export const MetricsSchema = z.object({
        precision: z.number().min(0).max(1),
        recall: z.number().min(0).max(1).optional(),
        f1: z.number().min(0).max(1).nullable(),
      });
    `,
    errors: [
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
    ],
  },
  {
    name: "three inline bounded string schemas with numeric separator equivalence",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.int().min(0).max(10_000),
        b: z.int().min(0).max(10000),
        c: z.int().min(0).max(10_000).default(0),
      });
    `,
    errors: [
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
    ],
  },
  {
    name: "three inline regex schemas",
    code: `
      import { z } from "zod";
      export const S = z.object({
        a: z.string().regex(/^[a-f0-9]{64}$/u),
        b: z.string().regex(/^[a-f0-9]{64}$/u),
        c: z.string().regex(/^[a-f0-9]{64}$/u),
      });
    `,
    errors: [
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
    ],
  },
  {
    name: "three inline Zod v4 check schemas with custom message",
    code: `
      import { z } from "zod/v4";
      export const PasswordFormSchema = z.object({
        current: z.string().check(z.minLength(8, "Password must be at least 8 characters")),
        next: z.string().check(z.minLength(8, "Password must be at least 8 characters")),
        confirm: z.string().check(z.minLength(8, "Password must be at least 8 characters")),
      });
    `,
    errors: [
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
    ],
  },
  {
    name: "three inline constant-bound schemas",
    code: `
      import { z } from "zod";
      const MAX_NOTE = 500;
      export const S = z.object({
        a: z.string().max(MAX_NOTE),
        b: z.string().max(MAX_NOTE),
        c: z.string().max(MAX_NOTE),
      });
    `,
    errors: [
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
    ],
  },
  {
    name: "bypasses earlier module-level regex schema",
    code: `
      import { z } from "zod";
      const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);
      export const S = z.object({
        a: HashSchema,
        b: z.string().regex(/^[a-f0-9]{64}$/u).optional(),
      });
    `,
    errors: [{ messageId: "reuseNamed", data: { name: "HashSchema" } }],
  },
  {
    name: "bypasses earlier module-level constant-bound schema",
    code: `
      import { z } from "zod";
      const SHORT = 80;
      const ShortTextSchema = z.string().max(SHORT);
      export const S = z.object({
        a: ShortTextSchema,
        b: z.string().max(SHORT),
      });
    `,
    errors: [{ messageId: "reuseNamed", data: { name: "ShortTextSchema" } }],
  },
  {
    name: "handles aliased zod import and @hono/zod-openapi",
    code: `
      import { z as zod } from "@hono/zod-openapi";
      export const S = zod.object({
        a: zod.int().min(1).max(32),
        b: zod.int().min(1).max(32),
        c: zod.int().min(1).max(32),
      });
    `,
    errors: [
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
      { messageId: "repeatInline" },
    ],
  },
];

const crossValid: readonly CrossCase[] = [
  {
    title: "sole exported canonical schema is not reported when another file copies it",
    owner: 'import { z } from "zod";\nconst HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);\nexport const A = z.object({ h: HashSchema });',
    copy: 'import { z } from "zod";\nexport const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
  },
  {
    title: "generic multi-bound schema is not reported across files",
    owner: 'import { z } from "zod";\nexport const A = z.object({ x: z.string().min(1).max(64) });',
    copy: 'import { z } from "zod";\nexport const B = z.object({ y: z.string().min(1).max(64) });',
  },
  {
    title: "short regex (<10 chars) is not reported across files",
    owner: 'import { z } from "zod";\nexport const A = z.object({ x: z.string().regex(/^\\d+$/) });',
    copy: 'import { z } from "zod";\nexport const B = z.object({ y: z.string().regex(/^\\d+$/) });',
  },
  {
    title: "different regex flags do not match across files",
    owner: 'import { z } from "zod";\nexport const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
    copy: 'import { z } from "zod";\nexport const OtherSchema = z.string().regex(/^[a-f0-9]{64}$/);',
  },
  {
    title: "different imported targets with the same local name do not match",
    extraFiles: [
      { path: "src/a-id.ts", source: 'import { z } from "zod";\nexport const IdSchema = z.string().brand<"A">();' },
      { path: "src/b-id.ts", source: 'import { z } from "zod";\nexport const IdSchema = z.string().brand<"B">();' },
    ],
    owner: 'import { z } from "zod";\nimport { IdSchema } from "./a-id";\nexport const A = z.string().min(1).pipe(IdSchema);',
    copy: 'import { z } from "zod";\nimport { IdSchema } from "./b-id";\nexport const B = z.string().min(1).pipe(IdSchema);',
  },
  {
    title: "peer in another package is not reported",
    packages: ["packages/one", "packages/two"],
    ownerPath: "packages/one/src/a.ts",
    copyPath: "packages/two/src/b.ts",
    owner: 'import { z } from "zod";\nexport const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
    copy: 'import { z } from "zod";\nconst HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
  },
  {
    title: "peer in a test file is ignored",
    ownerPath: "src/owner.test.ts",
    owner: 'import { z } from "zod";\nexport const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
    copy: 'import { z } from "zod";\nconst HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
  },
  {
    title: "peer in a story file is ignored",
    ownerPath: "src/owner.stories.tsx",
    owner: 'import { z } from "zod";\nexport const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
    copy: 'import { z } from "zod";\nconst HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
  },
  {
    title: "generated peer file is ignored",
    owner: '// @generated\nimport { z } from "zod";\nexport const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
    copy: 'import { z } from "zod";\nconst HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
  },
  {
    title: "different module-local constants with the same name do not match across files",
    owner: 'import { z } from "zod";\nconst MAX = 64;\nexport const A = z.string().regex(/^[a-z0-9-]+$/u).max(MAX);',
    copy: 'import { z } from "zod";\nconst MAX = 256;\nexport const B = z.string().regex(/^[a-z0-9-]+$/u).max(MAX);',
  },
  {
    title: "module-level Number shadows global Number.MAX_SAFE_INTEGER",
    owner: 'import { z } from "zod";\nconst Number = { MAX_SAFE_INTEGER: 100 };\nexport const A = z.int().positive().max(Number.MAX_SAFE_INTEGER);',
    copy: 'import { z } from "zod";\nexport const B = z.int().positive().max(Number.MAX_SAFE_INTEGER);',
  },
];

const crossInvalid: readonly (CrossCase & {
  readonly messageId: "sharedInPackage" | "duplicatedInPackage";
  readonly count?: number;
})[] = [
  {
    title: "inline copy of regex exported in sibling module",
    messageId: "sharedInPackage",
    owner: 'import { z } from "zod";\nexport const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
    copy: 'import { z } from "zod";\nexport const Artifact = z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/u) });',
  },
  {
    title: "non-exported duplicate regex across two modules",
    messageId: "duplicatedInPackage",
    owner: 'import { z } from "zod";\nconst HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);\nexport const A = z.object({ digest: HashSchema });',
    copy: 'import { z } from "zod";\nconst DigestSchema = z.string().regex(/^[a-f0-9]{64}$/u);\nexport const B = z.object({ digest: DigestSchema });',
  },
  {
    title: "both modules export identical regex schema",
    messageId: "duplicatedInPackage",
    owner: 'import { z } from "zod";\nexport const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
    copy: 'import { z } from "zod";\nexport const DigestSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
  },
  {
    title: "shared imported pipe target repeated across modules",
    messageId: "duplicatedInPackage",
    extraFiles: [
      { path: "src/org-id.ts", source: 'import { z } from "zod";\nexport const OrganizationIdSchema = z.string().brand<"OrgId">();' },
    ],
    owner: 'import { z } from "zod";\nimport { OrganizationIdSchema } from "./org-id";\nconst OrgInputSchema = z.string().min(1).pipe(OrganizationIdSchema);\nexport const A = z.object({ orgId: OrgInputSchema });',
    copy: 'import { z } from "zod";\nimport { OrganizationIdSchema as OrgId } from "./org-id";\nexport const B = z.object({ orgId: z.string().min(1).pipe(OrgId) });',
  },
  {
    title: "shared imported range constants repeated across modules",
    messageId: "duplicatedInPackage",
    extraFiles: [
      { path: "src/ranges.ts", source: "export const SPEED_RANGE = { min: 0.5, max: 2 } as const;" },
    ],
    owner: 'import { z } from "zod";\nimport { SPEED_RANGE } from "./ranges";\nexport const A = z.object({ speed: z.number().min(SPEED_RANGE.min).max(SPEED_RANGE.max) });',
    copy: 'import { z } from "zod";\nimport { SPEED_RANGE } from "./ranges";\nexport const B = z.object({ speed: z.number().min(SPEED_RANGE.min).max(SPEED_RANGE.max).optional() });',
  },
  {
    title: "shared custom validation message repeated across modules",
    messageId: "sharedInPackage",
    owner: 'import { z } from "zod";\nexport const ProviderIdSchema = z.string().min(1, "Provider is required").max(255);',
    copy: 'import { z } from "zod";\nexport const B = z.object({ providerId: z.string().min(1, "Provider is required").max(255) });',
  },
  {
    title: "Zod v4 check custom message repeated across modules",
    messageId: "duplicatedInPackage",
    owner: 'import { z } from "zod/v4";\nexport const A = z.object({ password: z.string().check(z.minLength(8, "Password must be at least 8 characters")) });',
    copy: 'import { z } from "zod/v4";\nexport const B = z.object({ password: z.string().check(z.minLength(8, "Password must be at least 8 characters")) });',
  },
  {
    title: "exported optional schema does not claim sole canonical ownership",
    messageId: "duplicatedInPackage",
    owner: 'import { z } from "zod";\nexport const OptionalHashSchema = z.string().regex(/^[a-f0-9]{64}$/u).optional();',
    copy: 'import { z } from "zod";\nexport const A = z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/u) });',
  },
  {
    title: "type-only export does not claim runtime canonical ownership",
    messageId: "duplicatedInPackage",
    owner: 'import { z } from "zod";\nconst HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);\nexport type { HashSchema };',
    copy: 'import { z } from "zod";\nexport const Consumer = z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/u) });',
  },
  {
    title: "peer-exported schema reports sharedInPackage on both local const and inline copy without contradictory reuseNamed",
    messageId: "sharedInPackage",
    count: 2,
    owner: 'import { z } from "zod";\nexport const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);',
    copy: 'import { z } from "zod";\nconst LocalHash = z.string().regex(/^[a-f0-9]{64}$/u);\nexport const Consumer = z.object({ a: LocalHash, b: z.string().regex(/^[a-f0-9]{64}$/u) });',
  },
];

write("cited/package.json", "{}");
write("cited/src/hashes.ts", 'import { z } from "zod";\n\nexport const HashSchema = z.string().regex(/^[a-f0-9]{64}$/u);\n');

ruleTester({ cwd: root }).run("prefer-shared-zod-constraint", rule, {
  valid: [
    ...singleFileValid,
    ...crossValid.map((entry, idx) => place(entry, `cross-valid-${String(idx)}`)),
  ],
  invalid: [
    ...singleFileInvalid,
    ...crossInvalid.map((entry, idx) => ({
      ...place(entry, `cross-invalid-${String(idx)}`),
      errors: Array.from({ length: entry.count ?? 1 }, () => ({ messageId: entry.messageId })),
    })),
    {
      name: "cites the exported schema path and line number",
      filename: join(root, "cited/src/consumer.ts"),
      code: 'import { z } from "zod";\nexport const Consumer = z.object({ digest: z.string().regex(/^[a-f0-9]{64}$/u) });',
      errors: [{ messageId: "sharedInPackage", data: { other: "cited/src/hashes.ts:3" } }],
    },
  ],
});
