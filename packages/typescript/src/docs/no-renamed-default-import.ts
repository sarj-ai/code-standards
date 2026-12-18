/** @fileoverview no-renamed-default-import — the documentation and executable examples of `@sarj/no-renamed-default-import`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_RENAMED_DEFAULT_IMPORT_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Import a named default export under the name its module declares.",
  rationale: "A default import can take any local name, so `serializeStateToText` and `serializesStateToText` drift apart and searches for either miss the other.",
  remediation: "Export the function or class by name and import it with braces, or import the default under its declared name.",
  category: "maintainability",
  autofix: "safe",
  limitations: [
    "Reads relative imports of TypeScript or JavaScript modules whose default export is a named function or class declaration. Framework entrypoints such as Next.js pages, aliased and package imports, and default exports of expressions are not inspected.",
    "Autofix renames the local default import binding and all value references in the current file to the declared export name when the target name is a valid non-reserved identifier free of module, global, and enclosing-scope collisions.",
    "Autofix abstains when the local binding is re-exported, used in a shorthand object property, used as a JSX element tag with different leading capitalization, referenced in a type position (`TSTypeReference`, `TSTypeQuery`, `TSClassImplements`, `TSInterfaceHeritage`), shadowed in any enclosing scope, or when `eval`, `with`, or comments inside rewritten tokens are present.",
  ],
  examples: [
    { id: "declared-name", title: "Import under the declared name", outcome: "no-match", files: [{ path: "src/main.ts", source: "import serializeState from './serialize';\nexport const text = serializeState('ready');\n" }, { path: "src/serialize.ts", source: "export default function serializeState(state: string): string {\n  return state;\n}\n" }], focusPath: "src/main.ts", expectedCount: 0, public: true },
    { id: "renamed-default", title: "Do not rename a named default export", outcome: "match", files: [{ path: "src/main.ts", source: "import serializeState from './serialize';\nexport const text = serializeState('ready');\n" }, { path: "src/serialize.ts", source: "export default function serializesState(state: string): string {\n  return state;\n}\n" }], fixedFiles: [{ path: "src/main.ts", source: "import serializesState from './serialize';\nexport const text = serializesState('ready');\n" }], focusPath: "src/main.ts", expectedCount: 1, public: true },
  ],
} as const satisfies RuleDocumentation;
