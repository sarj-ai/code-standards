/** @fileoverview no-copied-zod-enum-members — the documentation and executable examples of `@sarj/no-copied-zod-enum-members`. */

import type { RuleDocumentation } from "../documentation.js";

const MANIFEST = '{ "name": "shop" }\n';

export const NO_COPIED_ZOD_ENUM_MEMBERS_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Build a `z.enum` from the closed set that another module of the package already exports, instead of writing its members again.",
  rationale:
    "The compiler does not ask for a new member in both places when `type JobStatus = \"queued\" | \"running\" | \"done\"` is in one file and `z.enum([\"queued\", \"running\", \"done\"])` in another. When someone adds `\"failed\"` to the type, the schema still compiles, also with `satisfies z.ZodType<Job>`, because it may accept less than the type. The first failed job is then refused at run time, or replaced without a word if the schema has `.catch(...)`.",
  remediation:
    "Write the members once, in a module that both files can import: `export const JOB_STATUSES = [\"queued\", \"running\", \"done\"] as const; export type JobStatus = (typeof JOB_STATUSES)[number];`. Then use `z.enum(JOB_STATUSES)`. If a schema has them already, use that schema, and derive the type with `z.infer`.",
  category: "maintainability",
  autofix: "none",
  limitations: [
    "Compares `z.enum([...])` with the unions of texts, the `as const` lists and the `z.enum` schemas that other TypeScript files under the same nearest package.json export, and with the unions written inside their exported interfaces and types, such as `interface Job { status: \"queued\" | \"running\" | \"done\" }`. A field is named only if no set with a name of its own matches. Copies in another package are not reported. `prefer-zod-infer` covers a type beside a schema of the same name in one file, and `prefer-shared-zod-enum` covers repeated enums in one file.",
    "The members must be equal in any order, and there must be at least three. Of exactly three, all words of one name must be in the other, the name of the set or field or that of the property or constant that holds the enum, as with `JobStatus` and `status`. Only the key of a field counts, not the type that holds it. So a `level` with the same three members as an unrelated `RiskLevel` or `Skill[\"level\"]` is reported, and so are four equal members under any names.",
    "The rule doesn't check imports. When the other module already imports this one, importing it here makes a cycle, which can fail while the modules load, and a route can't use a list from a `\"use client\"` file: move the set to a module of its own. A shared list may have another order, which matters when a form shows `.options`.",
    "Two contracts that must change apart, such as the answer of an outside service and the type of this program, can have equal members today. Say so in a comment between the brackets: any comment there silences the rule.",
    "`export type`, `export interface` or `export const` (optionally with `declare` or leading spaces) must start a line of the other file, and the set must be written without comments, escapes or spreads. `export { Status }`, a list without `as const`, a list or schema with a type annotation, a schema with a custom message or of another Zod version, and objects with `as const` are not read. Inside a type, plain and optional fields, nested objects, arrays written with `[]`, and object branches of unions and intersections are read; intersected literal unions, intersected arrays, fields narrowed by an intersection, function types, methods, type arguments such as `Readonly<{ ... }>`, and types with parameters of their own are not. The index is built once per process.",
    "Of two exported schemas with equal members, at most one is reported. Two with one name and the same order are left to `no-duplicate-type-declaration`. Tests, stories and generated files are excluded on both sides, and so are sets in folders such as `fixtures`, `vendor` and `integration`.",
  ],
  references: ["https://zod.dev/api#enums"],
  examples: [
    {
      id: "shared-list",
      title: "The type and the schema read one list",
      outcome: "no-match",
      files: [
        { path: "package.json", source: MANIFEST },
        { path: "src/job.ts", source: 'export const JOB_STATUSES = ["queued", "running", "done"] as const;\nexport type JobStatus = (typeof JOB_STATUSES)[number];\n' },
        { path: "src/stored-job.ts", source: 'import { z } from "zod";\n\nimport { JOB_STATUSES } from "./job";\n\nexport const StoredJobSchema = z.object({ id: z.string(), status: z.enum(JOB_STATUSES) });\n' },
      ],
      focusPath: "src/stored-job.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "copied-union",
      title: "The schema writes the members of the type again",
      outcome: "match",
      files: [
        { path: "package.json", source: MANIFEST },
        { path: "src/job.ts", source: 'export type JobStatus = "queued" | "running" | "done";\n' },
        { path: "src/stored-job.ts", source: 'import { z } from "zod";\n\nexport const StoredJobSchema = z.object({ id: z.string(), status: z.enum(["queued", "running", "done"]) });\n' },
      ],
      focusPath: "src/stored-job.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "shared-list-field",
      scenarioId: "field-union",
      title: "The field and the schema read one list",
      outcome: "no-match",
      files: [
        { path: "package.json", source: MANIFEST },
        { path: "src/job.ts", source: 'export const JOB_STATUSES = ["queued", "running", "done"] as const;\n\nexport interface Job {\n  id: string;\n  status: (typeof JOB_STATUSES)[number];\n}\n' },
        { path: "src/stored-job.ts", source: 'import { z } from "zod";\n\nimport { JOB_STATUSES } from "./job";\n\nexport const StoredJobSchema = z.object({ id: z.string(), status: z.enum(JOB_STATUSES) });\n' },
      ],
      focusPath: "src/stored-job.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "copied-field",
      scenarioId: "field-union",
      title: "The schema writes the members of a field again",
      outcome: "match",
      files: [
        { path: "package.json", source: MANIFEST },
        { path: "src/job.ts", source: 'export interface Job {\n  id: string;\n  status: "queued" | "running" | "done";\n}\n' },
        { path: "src/stored-job.ts", source: 'import { z } from "zod";\n\nexport const StoredJobSchema = z.object({ id: z.string(), status: z.enum(["queued", "running", "done"]) });\n' },
      ],
      focusPath: "src/stored-job.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
