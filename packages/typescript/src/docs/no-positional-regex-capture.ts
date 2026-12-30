/** @fileoverview no-positional-regex-capture — the documentation and executable examples of `@sarj/no-positional-regex-capture`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_POSITIONAL_REGEX_CAPTURE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Prefer named capture groups over multiple positional regex capture reads.",
  rationale: "Indexing multiple regex capture groups by number breaks silently when a group is inserted, removed, or reordered, and forces readers to count parentheses to know which field each index extracts.",
  remediation: "Name the capture groups in the regular expression, guard `match?.groups !== undefined`, and destructure them from `match.groups` (avoiding dot access on index signatures), or destructure the match array with descriptive names (`const [, first, second] = match`) when the pattern is external or dynamic.",
  category: "maintainability",
  requiresTypeInformation: false,
  autofix: "none",
  limitations: [
    "Reports once per match binding when two or more distinct positive capture indices (`>= 1`) are read through numeric indexing (`match[1]`, `match?.[2]`) or `.at(n)` calls. Reading only index `0`, reading a single capture group repeatedly, or destructuring the match array does not trigger a warning.",
    "Recognizes RegExp.exec, non-global string.match, string.matchAll iteration, RegExpExecArray annotations, local aliases and same-file helpers called only with matches. String methods require local evidence that the receiver is a string. Imported types, opaque calls, mixed array inputs and unknown match flags can hide captures.",
    "Skips test files and generated files.",
  ],
  examples: [
    {
      id: "positional-endpoint-captures",
      scenarioId: "parse-endpoint",
      title: "Read host and port by capture group number",
      outcome: "match",
      files: [{
        path: "endpoint.ts",
        source: [
          "const ENDPOINT_RE = /^([^:]+):(\\d+)$/;",
          "",
          "export function parseEndpoint(input: string): { host: string; port: number } | null {",
          "  const match = ENDPOINT_RE.exec(input);",
          "  if (match === null) return null;",
          "  return { host: match[1] ?? '', port: Number(match[2]) };",
          "}",
        ].join("\n"),
      }],
      focusPath: "endpoint.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "named-endpoint-captures",
      scenarioId: "parse-endpoint",
      title: "Destructure named capture groups from match.groups",
      outcome: "no-match",
      files: [{
        path: "endpoint.ts",
        source: [
          "const ENDPOINT_RE = /^(?<host>[^:]+):(?<port>\\d+)$/;",
          "",
          "export function parseEndpoint(input: string): { host: string; port: number } | null {",
          "  const match = ENDPOINT_RE.exec(input);",
          "  if (match?.groups === undefined) return null;",
          "  const { host, port } = match.groups;",
          "  if (host === undefined || port === undefined) return null;",
          "  return { host, port: Number(port) };",
          "}",
        ].join("\n"),
      }],
      focusPath: "endpoint.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
