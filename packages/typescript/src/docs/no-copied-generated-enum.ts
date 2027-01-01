/** @fileoverview no-copied-generated-enum — the documentation and executable examples of `@sarj/no-copied-generated-enum`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_COPIED_GENERATED_ENUM_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Import an enum the generated API client already exports instead of re-spelling its members.",
  rationale: "A hand copy of a backend enum stays complete only until the backend adds a member; then the copy rejects valid responses or maps the new member to a default.",
  remediation: "Import the generated type or schema (`TranscriptRole`, `zTranscriptRole`), or tie a label map to it with `satisfies Record<TranscriptRole, string>`.",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Reads `*.gen.ts` files under the package's `src` and under the `src` of installed dependencies listed in its `package.json`, and collects PascalCase string-literal unions (`export type X = 'a' | 'b';` or a `X: \"a\" | \"b\";` schema entry).",
    "Reports a `z.enum([...])`, an untyped `[...] as const` array, a string-literal union (a type alias, or written inline in a property, parameter or type argument; `null` and `undefined` are ignored), or an object typed `Record<string, V>` whose member or key set equals one of them. Subsets, supersets and sets tied by `satisfies` or a type annotation are not reported.",
    "Does not report a union that selects keys or members of another type (`Pick<Row, 'ar' | 'en'>`, `Omit`, `Extract`, `Exclude`, `Row['ar' | 'en']`), or an inline union of HTTP methods (`'GET' | 'POST'`).",
  ],
  examples: [
    { id: "imported-enum", title: "Import the generated enum", outcome: "no-match", files: [{ path: "package.json", source: "{ \"name\": \"web\" }\n" }, { path: "src/api/schema.gen.ts", source: "export type MeasurementComponent = 'llm' | 'stt' | 'tts';\n" }, { path: "src/labels.ts", source: "import type { MeasurementComponent } from './api/schema.gen';\nexport const COMPONENTS = { llm: 'Model', stt: 'Speech to text', tts: 'Speech' } satisfies Record<MeasurementComponent, string>;\n" }], focusPath: "src/labels.ts", expectedCount: 0, public: true },
    { id: "copied-enum", title: "Do not re-spell a generated enum", outcome: "match", files: [{ path: "package.json", source: "{ \"name\": \"web\" }\n" }, { path: "src/api/schema.gen.ts", source: "export type MeasurementComponent = 'llm' | 'stt' | 'tts';\n" }, { path: "src/labels.ts", source: "export const COMPONENTS: Record<string, string> = { llm: 'Model', stt: 'Speech to text', tts: 'Speech' };\n" }], focusPath: "src/labels.ts", expectedCount: 1, public: true },
    { id: "imported-inline-enum", scenarioId: "inline", title: "Use the generated enum in a prop", outcome: "no-match", files: [{ path: "package.json", source: "{ \"name\": \"web\" }\n" }, { path: "src/api/schema.gen.ts", source: "export type OrderChannel = 'phone' | 'web';\n" }, { path: "src/order-row.ts", source: "import type { OrderChannel } from './api/schema.gen';\nexport interface OrderRowProps {\n  readonly channel: OrderChannel | null;\n}\n" }], focusPath: "src/order-row.ts", expectedCount: 0, public: true },
    { id: "copied-inline-enum", scenarioId: "inline", title: "Do not re-spell a generated enum in a prop", outcome: "match", files: [{ path: "package.json", source: "{ \"name\": \"web\" }\n" }, { path: "src/api/schema.gen.ts", source: "export type OrderChannel = 'phone' | 'web';\n" }, { path: "src/order-row.ts", source: "export interface OrderRowProps {\n  readonly channel: 'phone' | 'web' | null;\n}\n" }], focusPath: "src/order-row.ts", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
