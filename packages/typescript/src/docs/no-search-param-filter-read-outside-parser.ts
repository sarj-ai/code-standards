/** @fileoverview no-search-param-filter-read-outside-parser — the documentation and executable examples of `@sarj/no-search-param-filter-read-outside-parser`. */

import type { RuleDocumentation } from "../documentation.js";

const OPTIONS = [{ filterKeys: ["status", "direction"], parserModules: ["src/filters/**"] }] as const;

export const NO_SEARCH_PARAM_FILTER_READ_OUTSIDE_PARSER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Read configured filter keys from search params only inside the filter parser module.",
  rationale:
    "When each component reads a filter key from the URL itself, defaults, validation and the spelling of that filter drift apart, and a new filter value works in one list and not in another.",
  remediation: "Parse the filter key in the shared parser module and have components use its typed result.",
  category: "maintainability",
  requiresTypeInformation: false,
  limitations: [
    "The rule is inactive until `filterKeys` is set; `parserModules` lists the glob patterns, relative to the working directory, of the files allowed to read those keys.",
    "A receiver counts as search params when it is bound to `useSearchParams()` from `next/navigation`, `new URLSearchParams(...)`, a `.searchParams` member (also destructured, as in `const { searchParams } = new URL(url)`), or a parameter typed with a `SearchParams` name. `get`, `getAll` and `has` calls are checked when the key is a literal or a same-file `const` string.",
    "The page `searchParams` prop, awaited or not, and `Object.fromEntries` of a params object are treated as plain records: a member read or destructure of a filter key is reported.",
  ],
  examples: [
    {
      id: "parser-module",
      title: "The parser module reads the key",
      outcome: "no-match",
      ruleOptions: OPTIONS,
      files: [{ path: "src/filters/parse.ts", source: "export function parseStatus(params: URLSearchParams): string {\n  return params.get(\"status\") ?? \"all\";\n}\n" }],
      focusPath: "src/filters/parse.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "component-reads-key",
      title: "A component reads the key directly",
      outcome: "match",
      ruleOptions: OPTIONS,
      files: [{
        path: "src/list.tsx",
        source: "import { useSearchParams } from \"next/navigation\";\n\nexport function List() {\n  const params = useSearchParams();\n  return <p>{params.get(\"status\")}</p>;\n}\n",
      }],
      focusPath: "src/list.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
