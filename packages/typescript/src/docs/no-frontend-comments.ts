/** @fileoverview no-frontend-comments — the documentation and executable examples of `@sarj/no-frontend-comments`. */

import type { RuleDocumentation } from "../documentation.js";

export type Options = readonly [{ readonly allFiles?: boolean; readonly privateJsDoc?: boolean }];

export const NO_FRONTEND_COMMENTS_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Express behavior through code instead of prose comments.",
  rationale: "Prose comments can drift from executable behavior and conceal names, types or structure that should communicate the same information.",
  remediation: "Use clear names, types, helpers and assertions, then remove the comment. Move tool settings into their owning configuration where supported. The fix clears isolated empty comment lines and uses a separating space for isolated inline empty comments. Review other comments and their contracts manually.",
  category: "maintainability",
  autofix: "safe",
  limitations: [
    "Reports every actual line, block, JSDoc and JSX comment in maintained frontend source, including legal notices and executable directives. The existing no-test-comments rule owns maintained test files and applies the same blanket frontend ban, avoiding duplicate diagnostics between these two rules. Strings, template data, rendered JSX text and generated/vendor sources are excluded.",
    "Frontend scope is established by JSX-capable extensions, use client/use server directives, framework imports, or the nearest package manifest declaring a frontend framework dependency. Pure helpers in those packages are included. Set allFiles: true on both this rule and no-test-comments in a frontend Oxlint override for dependency-free or unsupported frameworks; file names alone do not infer application ownership.",
    "The managed preset enables allFiles at error level. Outside frontend-owned source, it preserves shebangs, compiler, lint and formatter directives, coverage pragmas, bundler annotations, source URLs, secret-scanner pragmas, legal headers and JSDoc with @deprecated.",
    "Set privateJsDoc: true to report, outside frontend-owned source, only JSDoc directly above a function that the file does not export. Functions exported by name, as default, through an exported alias or object, or by assignment to module.exports or exports keep their JSDoc; an export through a call such as Object.assign is not recognized. Comments separated from the function by a blank line also stay, as do tagged file headers, legal headers, tool directives, @deprecated notices and the type tags of JavaScript files. Overloaded functions, annotated function variables, class members, constants and types are not checked. allFiles covers every comment and takes precedence.",
    "Automatic fixes require a whitespace-only line or single-line block comment with no other comment on the same or neighboring lines. At the end of a line the fix clears the comment and its padding, preserving the line ending. Between tokens it uses one separating space. Comments overlapping JSX regions, multiline comments, nonempty comments and comments owned by the test rule remain manual.",
  ],
  examples: [
    { id: "frontend-prose", title: "Express view behavior in code", outcome: "match", files: [{ path: "src/view.tsx", source: "// Show current status\nexport const View = () => <p>Ready</p>;" }], focusPath: "src/view.tsx", expectedCount: 1, public: true },
    { id: "named-view", title: "The view expresses its behavior", outcome: "no-match", files: [{ path: "src/view.tsx", source: "export const View = () => <p>Ready</p>;" }], focusPath: "src/view.tsx", expectedCount: 0, public: true },
    { id: "package-helper", scenarioId: "package", title: "A plain helper belongs to its frontend package", outcome: "match", files: [{ path: "package.json", source: "{\"private\":true,\"dependencies\":{\"react\":\"19.2.0\"}}" }, { path: "src/helper.ts", source: "// Frontend helper\nexport const ready = true;" }], focusPath: "src/helper.ts", expectedCount: 1, public: true },
    { id: "package-helper-code", scenarioId: "package", title: "The helper expresses its behavior in code", outcome: "no-match", files: [{ path: "package.json", source: "{\"private\":true,\"dependencies\":{\"react\":\"19.2.0\"}}" }, { path: "src/helper.ts", source: "export const ready = true;" }], focusPath: "src/helper.ts", expectedCount: 0, public: true },
    { id: "private-jsdoc", scenarioId: "private-jsdoc", title: "A private helper documents no public contract", outcome: "match", ruleOptions: [{ privateJsDoc: true }], files: [{ path: "src/worker.ts", source: "/** Turn the count into a label. */\nfunction countLabel(count: number) { return `${count} jobs`; }\nexport const label = countLabel(2);" }], focusPath: "src/worker.ts", expectedCount: 1, public: true },
    { id: "private-jsdoc-removed", scenarioId: "private-jsdoc", title: "The helper's name says what it returns", outcome: "no-match", ruleOptions: [{ privateJsDoc: true }], files: [{ path: "src/worker.ts", source: "function countLabel(count: number) { return `${count} jobs`; }\nexport const label = countLabel(2);" }], focusPath: "src/worker.ts", expectedCount: 0, public: true },
    { id: "empty-comment-separator", scenarioId: "empty-comment", title: "Keep a separating space when removing an empty comment", outcome: "match", files: [{ path: "src/helper.tsx", source: "export function identity(value: number) { return/**/value; }" }], fixedFiles: [{ path: "src/helper.tsx", source: "export function identity(value: number) { return value; }" }], focusPath: "src/helper.tsx", expectedCount: 1, public: true },
    { id: "empty-comment-removed", scenarioId: "empty-comment", title: "Preserve the return expression without a comment", outcome: "no-match", files: [{ path: "src/helper.tsx", source: "export function identity(value: number) { return value; }" }], focusPath: "src/helper.tsx", expectedCount: 0, public: true },
    { id: "empty-comment-in-example", title: "An empty separator keeps its illustrated example attached", outcome: "match", files: [{ path: "src/helper.tsx", source: "// Extend the configuration with this example.\n//\n//   export default configure();\nexport const ready = true;" }], focusPath: "src/helper.tsx", expectedCount: 3 },
  ],
} as const satisfies RuleDocumentation<Options>;
