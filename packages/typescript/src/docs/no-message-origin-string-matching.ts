/** @fileoverview no-message-origin-string-matching — source-owned documentation and executable examples. */
import type { RuleDocumentation } from "../documentation.js";

export const NO_MESSAGE_ORIGIN_STRING_MATCHING_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Compare incoming browser message origins against exact trusted origins.",
  rationale:
    "Prefix, suffix and substring checks do not establish an origin trust boundary. For example, https://trusted.example.attacker.invalid passes a prefix check against https://trusted.example.",
  remediation:
    "Compare exact allowlisted origins or parse the origin and validate the intended scheme, host and port. Reject opaque null origins unless a separately verified source/capability contract establishes trust; do not require an experimental Origin API.",
  category: "security",
  requiresTypeInformation: false,
  limitations: [
    "Tracks message listeners registered on ambient addEventListener, window, self or globalThis (via addEventListener or onmessage), including inline callbacks, stable local functions, addEventListener handleEvent objects, and single-argument bind wrappers.",
    "Follows un-reassigned event parameters (including after a TypeScript this parameter), destructured or aliased event.origin bindings, empty-string fallbacks, case/whitespace normalizers, startsWith/endsWith/includes/indexOf/lastIndexOf, and string or unanchored regex checks via search/match/test/exec.",
    "Anchored full-string regular expressions (with ^ and $ covering every branch, including grouped alternations and /v character classes), dynamic regular expressions, cross-file authorization helpers, non-window MessagePort/WebSocket listeners, ordinary object.origin strings and shadowed globals are preserved.",
    "This detects imprecise incoming origin matching, not all missing authorization checks. Outgoing target origins remain owned by Unicorn's require-post-message-target-origin rule.",
  ],
  references: [
    "https://github.com/GoogleChrome/modern-web-guidance/blob/4dd968349e54ca45a05dd5c818fb035c9054b022/skills/modern-web-guidance/guides/security/validate-origins.md",
    "https://github.com/GoogleChrome/modern-web-guidance/blob/4dd968349e54ca45a05dd5c818fb035c9054b022/skills/modern-web-guidance/guides/security/security.md",
  ],
  examples: [
    {
      id: "exact-origin",
      title: "Compare an explicit trusted origin",
      outcome: "no-match",
      files: [
        {
          path: "src/listener.ts",
          source:
            'window.addEventListener("message", event => { if (event.origin === "https://trusted.example") accept(event.data); });',
        },
      ],
      focusPath: "src/listener.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "prefix-origin",
      title: "Review a spoofable origin prefix",
      outcome: "match",
      files: [
        {
          path: "src/listener.ts",
          source:
            'window.addEventListener("message", event => { if (event.origin.startsWith("https://trusted.example")) accept(event.data); });',
        },
      ],
      focusPath: "src/listener.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "named-listener-exact",
      scenarioId: "named-listener",
      title: "Validate the exact origin inside a named listener",
      outcome: "no-match",
      files: [
        {
          path: "src/listener.ts",
          source:
            'const onMessage = ({ origin, data }: MessageEvent) => { if (origin === window.location.origin) accept(data); };\nwindow.addEventListener("message", onMessage);',
        },
      ],
      focusPath: "src/listener.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "named-listener-prefix",
      scenarioId: "named-listener",
      title: "Review a spoofable prefix check inside a named listener",
      outcome: "match",
      files: [
        {
          path: "src/listener.ts",
          source:
            'const onMessage = ({ origin, data }: MessageEvent) => { if (origin.startsWith("https://trusted.example")) accept(data); };\nwindow.addEventListener("message", onMessage);',
        },
      ],
      focusPath: "src/listener.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
