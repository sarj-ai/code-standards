/** @fileoverview no-unproven-zod-custom — the documentation and executable examples of `@sarj/no-unproven-zod-custom`. */

import type { RuleDocumentation } from "../documentation.js";

const ZOD = [{ module: "zod", version: "4.6.7" }] as const;

export const NO_UNPROVEN_ZOD_CUSTOM_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Do not give z.custom a plain data, callable, or method-bearing type that its check does not prove.",
  rationale:
    "Zod only runs the callback of `z.custom<T>(check)`, and `parse` returns the raw value as `T`. When the check does not prove `T`, that is a type assertion that looks like validation: a missing or misspelt field, a non-callable value, or a host binding without its required methods gets through the boundary and fails later, far away.",
  remediation:
    "For plain data, describe the shape with `z.object`, `z.enum`, `z.array` or `z.discriminatedUnion` and take the type from `z.infer`, so the fields are checked and written once (`z.looseObject` keeps unknown keys; with `exactOptionalPropertyTypes`, write `field?: T` as `.exactOptional()`). For callable types, keep `z.custom` and check a module-level `z.function()` schema with `FnSchema.safeParse(value).success`. For method-bearing host bindings, keep `z.custom` so native `this` binding is preserved, and validate every required method and field with a module-level `z.looseObject({ ...: z.function() })` schema passed to `.safeParse(value).success`. For a type parameter, take the caller's schema as an argument.",
  category: "correctness",
  autofix: "none",
  limitations: [
    "Requires type information. Reports `custom` calls with one written type argument, imported by name, alias, default or namespace from `zod` or a `zod/` path. A type that is inferred or comes from an annotation is not read.",
    "Plain data is primitives, literals and enums reached through object types, arrays, tuples, unions and records. Class instances (`Date`, `Map`, `Blob`, `RegExp`, `URL`, and `class` declarations), `any`, `never`, symbol keys, nested type parameters, and non-method types of installed packages or the TypeScript library silence plain-data checks. So does a type that only claims `unknown`, `object`, `null` or `undefined`.",
    "Callable and constructable types require proving the value is a function (`z.function()`, `z.instanceof(Function)`, a callable predicate/schema, or `typeof value === \"function\"`) plus any required own methods or properties (including narrowed `name`/`length` literals). Method-bearing interfaces (excluding class instances and optional methods) require proving every required method is a function and every required plain-data field matches, via a schema/predicate, `instanceof`, or an object guard combined with inline checks; mixed unions containing callables or bindings require each disjunctive branch to prove at least one variant.",
    "A check proves the type of its type predicate, written or inferred, the input of a non-`.catch` schema when it returns `Schema.safeParse(value).success` (excluding fields wrapped in `.catch(...)`), `instanceof` checks whose constructor returns an assignable type, and inline `typeof` / literal equality checks on the parameter or its properties: directly, through a constant, `Object.getOwnPropertyDescriptor`, identity-preserving `safeParse(value).data`, post-guard destructuring or local helper, after null/undefined guards, through early `if (...) return false;` guards, `if (A) return true; return B;`, `if`/`else`, ternaries, or `&&` / `||` branches. Any other test counts as no proof, even a sound one: a comparison of plain-data fields by hand, membership in a list of known objects, an extra `length` test around a proven list, an early `return true` on an unproven branch, a helper imported from another module that returns `boolean` (except for ambient constructible classes), or a later `.refine`. A check without usable types, or with a generic predicate, is accepted.",
    "A schema that is used only for its type, and never parses, is reported too. Types beyond an internal size limit, such as a generic type that refers to a larger version of itself, are accepted.",
    "Any type with a `version` field is accepted when the check mentions `version`, even in a comment, or proves a literal `version`; its other fields are not compared. This is meant for saved state, where a full schema would replace the saved data with a fresh state, but it also hides a server reply that tests only its version.",
    "`any` proves nothing, and a field that the proof leaves out is unproven even when it is optional, also after `z.strictObject`, whose type does not say that other keys fail. A required field typed `string | undefined` is accepted when the proof has it as optional, so a missing key goes unnoticed. When one object proves a union that none of its members accepts, only the fields that all members share are compared for `any` and left-out fields. Schemas wrapped in `.catch(...)` are not trusted as proofs; an annotated `z.ZodType<T>` has an unknown input and is trusted by its output.",
    "When several proofs are joined with `&&`, or the data holds a brand or template literal, only a field that no proof mentions is reported. For a primitive or a literal union, only a missing check or a known proof that is too wide is reported; for a template literal, only a missing check. Branded primitives are accepted.",
    "`z.custom<string>().parse(1)` belongs to `no-invalid-zod-custom-parse`, so an unchecked primitive that parses a literal on the spot is not reported here. Generated files are excluded. In test files only type parameters are accepted.",
  ],
  references: ["https://zod.dev/api#custom"],
  examples: [
    {
      id: "described-draft",
      title: "Describe the fields and infer the type",
      outcome: "no-match",
      files: [{
        path: "src/draft.ts",
        source: 'import { z } from "zod";\n\nexport const DraftSchema = z.object({ amount: z.number(), payee: z.string() });\nexport type Draft = z.infer<typeof DraftSchema>;\n',
      }],
      focusPath: "src/draft.ts",
      expectedCount: 0,
      public: true,
      installedDependencies: ZOD,
    },
    {
      id: "asserted-draft",
      title: "A record check does not prove the fields",
      outcome: "match",
      files: [{
        path: "src/draft.ts",
        source: 'import { z } from "zod";\n\ninterface Draft {\n  readonly amount: number;\n  readonly payee: string;\n}\n\nconst isRecord = (value: unknown): value is Record<string, unknown> => typeof value === "object" && value !== null;\n\nexport const DraftSchema = z.custom<Draft>(isRecord);\n',
      }],
      focusPath: "src/draft.ts",
      expectedCount: 1,
      public: true,
      installedDependencies: ZOD,
    },
    {
      id: "opaque-binding",
      scenarioId: "queue",
      title: "A binding with verified methods keeps z.custom",
      outcome: "no-match",
      files: [{
        path: "src/queue-schema.ts",
        source: 'import { z } from "zod";\n\ninterface Queue {\n  readonly send: (message: string) => Promise<void>;\n}\n\nconst QueueShapeSchema = z.looseObject({ send: z.function() });\n\nexport const QueueSchema = z.custom<Queue>((value) => QueueShapeSchema.safeParse(value).success);\n',
      }],
      focusPath: "src/queue-schema.ts",
      expectedCount: 0,
      public: true,
      installedDependencies: ZOD,
    },
    {
      id: "asserted-messages",
      scenarioId: "queue",
      title: "An array check does not prove the messages",
      outcome: "match",
      files: [{
        path: "src/queue.ts",
        source: 'import { z } from "zod";\n\ninterface Message {\n  readonly body: string;\n}\n\nexport const MessagesSchema = z.custom<readonly Message[]>((value) => Array.isArray(value));\n',
      }],
      focusPath: "src/queue.ts",
      expectedCount: 1,
      public: true,
      installedDependencies: ZOD,
    },
    {
      id: "verified-binding",
      scenarioId: "binding",
      title: "Verify required methods and fields on a host binding",
      outcome: "no-match",
      files: [{
        path: "src/store-schema.ts",
        source: 'import { z } from "zod";\n\ninterface Store {\n  readonly name: string;\n  readonly query: (sql: string) => Promise<unknown>;\n}\n\nconst StoreShapeSchema = z.looseObject({ name: z.string(), query: z.function() });\n\nexport const StoreSchema = z.custom<Store>((value) => StoreShapeSchema.safeParse(value).success);\n',
      }],
      focusPath: "src/store-schema.ts",
      expectedCount: 0,
      public: true,
      installedDependencies: ZOD,
    },
    {
      id: "unproven-binding",
      scenarioId: "binding",
      title: "Property presence alone does not prove a callable method",
      outcome: "match",
      files: [{
        path: "src/store-schema.ts",
        source: 'import { z } from "zod";\n\ninterface Store {\n  readonly name: string;\n  readonly query: (sql: string) => Promise<unknown>;\n}\n\nexport const StoreSchema = z.custom<Store>((value) => typeof value === "object" && value !== null && "query" in value);\n',
      }],
      focusPath: "src/store-schema.ts",
      expectedCount: 1,
      public: true,
      installedDependencies: ZOD,
    },
  ],
} as const satisfies RuleDocumentation;
