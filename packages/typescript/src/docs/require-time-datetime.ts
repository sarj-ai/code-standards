/** @fileoverview require-time-datetime — the documentation and executable examples of `@sarj/require-time-datetime`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_TIME_DATETIME_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Require a machine-readable dateTime attribute on <time> elements when their text is not a valid HTML datetime value.",
  rationale:
    "The HTML Living Standard requires a `<time>` element without a `datetime` attribute to contain a valid machine-readable date, time, or duration microsyntax (such as `2027-01-02`, `14:30`, or `PT15M`). Rendering localized or human-readable text (such as `Jan 2`, `Today`, or `{formatDate(ts)}`) without `dateTime` violates the `<time>` content model and prevents browsers, calendars, and assistive tools from parsing the timestamp.",
  remediation:
    "Pass the underlying ISO 8601 date, time, or duration string in `dateTime={...}` (for example `<time dateTime={createdAt}>{formatDate(createdAt)}</time>`), or render a plain `<span>` if the text is not a machine-readable date or duration.",
  category: "correctness",
  references: [
    "https://html.spec.whatwg.org/multipage/text-level-semantics.html#the-time-element",
    "https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/time",
  ],
  limitations: [
    "Checks intrinsic `<time>` elements and Framer Motion `<motion.time>` / `<m.time>` counterparts.",
    "Accepts elements with a non-empty `dateTime` (or `datetime`) attribute, JSX prop spreads (`{...props}`), `dangerouslySetInnerHTML`, or static text matching an HTML Living Standard year, month, date, yearless date, 24-hour time, local/global datetime, timezone offset, week, or ISO 8601 duration.",
    "No autofix is provided because the underlying machine-readable ISO timestamp cannot be derived reliably from localized display text.",
  ],
  examples: [
    {
      id: "formatted-date-missing-datetime",
      scenarioId: "formatted-date",
      title: "Report <time> rendering formatted text without dateTime",
      outcome: "match",
      files: [
        {
          path: "src/activity-row.tsx",
          source: [
            "export function ActivityRow({ createdAt, label }: { createdAt: string; label: string }) {",
            "  return <time>{label}</time>;",
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/activity-row.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "formatted-date-with-datetime",
      scenarioId: "formatted-date",
      title: "Provide an ISO dateTime alongside formatted display text",
      outcome: "no-match",
      files: [
        {
          path: "src/activity-row.tsx",
          source: [
            "export function ActivityRow({ createdAt, label }: { createdAt: string; label: string }) {",
            "  return <time dateTime={createdAt}>{label}</time>;",
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/activity-row.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "human-literal-missing-datetime",
      scenarioId: "literal-date",
      title: "Report <time> with human-readable literal text and no dateTime",
      outcome: "match",
      files: [
        {
          path: "src/release-note.tsx",
          source: [
            "export function ReleaseNote() {",
            "  return <time>January 2, 2027</time>;",
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/release-note.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "iso-literal-without-datetime",
      scenarioId: "literal-date",
      title: "Accept <time> whose static text is already a valid HTML date",
      outcome: "no-match",
      files: [
        {
          path: "src/release-note.tsx",
          source: [
            "export function ReleaseNote() {",
            "  return <time>2027-01-02</time>;",
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/release-note.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
