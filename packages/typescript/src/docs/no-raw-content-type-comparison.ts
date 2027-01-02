/** @fileoverview no-raw-content-type-comparison — the documentation and executable examples of `@sarj/no-raw-content-type-comparison`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_RAW_CONTENT_TYPE_COMPARISON_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Normalize and strip parameters from `Content-Type` headers before comparing media types.",
  rationale:
    "Per RFC 9110 §8.3.1, HTTP `Content-Type` media types are case-insensitive and may carry optional whitespace and parameters such as `Application/JSON ; charset=utf-8`. Case-sensitive string checks, raw equality comparisons, set/array lookups, and trailing-semicolon prefix checks silently fail when clients send valid uppercase media types, extra parameters, or whitespace before `;`.",
  remediation:
    "Extract the media type before `;`, trim whitespace, and lowercase before comparing: `const mediaType = (headers.get(\"content-type\") ?? \"\").split(\";\", 1)[0]?.trim().toLowerCase() ?? \"\";`. Alternatively, match with a case-insensitive regular expression that allows optional whitespace around the media type and before `;`, such as `/^\\s*application\\/json\\s*(?:;|$)/i.test(contentType)`.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Tracks `Content-Type` reads from `headers.get(\"content-type\")`, `*.headers.get(\"content-type\")`, `await headers()`, typed `Headers`/`HeadersInit`/`IncomingHttpHeaders` parameters, destructured `{ headers: h }` parameters, `headers.find(...)?.[1]`/`at(1)` tuple lookups, `req.header(\"content-type\")`, `req.get(\"content-type\")`, `*.getHeader(\"content-type\")`, and `headers[\"content-type\"]` (case-insensitive header names), propagating case-folding, parameter stripping, and trimming through local aliases, unreassigned `let` bindings, object property reads, destructuring, fallbacks, conditionals, and same-file helper functions (up to 4 call levels deep).",
    "Reports case-sensitive `.includes()`, `.startsWith()`, `.endsWith()`, `.indexOf()`, `.lastIndexOf()`, `.match()`, `.search()`, `.test()`, `.exec()`, and `assert.match()`/`assert.doesNotMatch()` checks without case-folding or `/i`; `.endsWith()` checks on unstripped headers; media-type substring checks containing `;` without whitespace stripping; anchored media-type `/^type\\/sub$/i` regexes; and `===`, `!==`, `==`, `!=`, `Object.is()`, `.localeCompare()`, `switch`, `Set.has()`, and `Array`/`readonly string[]`/`Object.values()` `.includes()`/`.indexOf()` comparisons that do not case-fold, strip `;` parameters, and trim whitespace.",
    "Allows null/empty checks (`=== null`, `=== \"\"`), delimiter checks (`.includes(\";\")`), multipart `boundary` parameter checks (case-sensitive per RFC 2046), lowercased prefix checks without trailing `;` (`.toLowerCase().startsWith(\"audio/\")`), case-insensitive regular expressions allowing optional whitespace before `;`, `localeCompare` with `sensitivity: \"accent\"` or `\"base\"`, and non-header `Map`/`ReadonlyMap`/`URLSearchParams` `.get(\"content-type\")` or `Map.has()` calls.",
    "Reassigned variables and cross-module helper functions are not tracked. Tests and generated files are excluded.",
  ],
  references: [
    "https://www.rfc-editor.org/rfc/rfc9110.html#section-8.3.1",
    "https://developer.mozilla.org/en-US/docs/Web/HTTP/Reference/Headers/Content-Type",
  ],
  examples: [
    {
      id: "raw-content-type-check",
      title: "Raw Content-Type comparison fails on parameters or casing",
      outcome: "match",
      scenarioId: "parse-json-request",
      files: [{
        path: "src/server/handler.ts",
        source: 'export async function handleRequest(req: Request): Promise<unknown> {\n  const contentType = req.headers.get("content-type") ?? "";\n  if (contentType === "application/json") {\n    return await req.json();\n  }\n  return null;\n}\n',
      }],
      focusPath: "src/server/handler.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "normalized-media-type-check",
      title: "Strip parameters and lowercase before comparing media type",
      outcome: "no-match",
      scenarioId: "parse-json-request",
      files: [{
        path: "src/server/handler.ts",
        source: 'export async function handleRequest(req: Request): Promise<unknown> {\n  const mediaType = (req.headers.get("content-type") ?? "").split(";", 1)[0]?.trim().toLowerCase() ?? "";\n  if (mediaType === "application/json") {\n    return await req.json();\n  }\n  return null;\n}\n',
      }],
      focusPath: "src/server/handler.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
