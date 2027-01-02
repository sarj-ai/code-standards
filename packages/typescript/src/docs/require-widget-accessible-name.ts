/** @fileoverview require-widget-accessible-name — the documentation and executable examples of `@sarj/require-widget-accessible-name`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_WIDGET_ACCESSIBLE_NAME_DOCUMENTATION = {
  defaultLevel: "warning",
  summary:
    "Require ARIA progressbar, meter, listbox, and slider widgets and native <progress>/<meter> elements to expose an accessible name.",
  rationale:
    "WAI-ARIA 1.2 and axe-core (`aria-progressbar-name`, `aria-meter-name`, `aria-input-field-name`) require every `progressbar`, `meter`, `listbox`, and `slider` widget—and every native `<progress>` or `<meter>` element—to expose an accessible name. Without `aria-label` or `aria-labelledby`, assistive technologies announce only a generic widget role and numeric value without explaining what is loading, measured, or selected.",
  remediation:
    "Add `aria-labelledby` pointing to a visible label element, or add a concise `aria-label` (or wrap a native `<progress>`/`<meter>` in `<label>`).",
  category: "correctness",
  references: [
    "https://www.w3.org/TR/wai-aria-1.2/#progressbar",
    "https://www.w3.org/TR/wai-aria-1.2/#listbox",
    "https://www.w3.org/WAI/ARIA/apg/patterns/listbox/",
  ],
  limitations: [
    "Checks intrinsic HTML elements (and Framer Motion `motion.*` / `m.*` counterparts) with `role=\"progressbar\"`, `role=\"meter\"`, `role=\"listbox\"`, or `role=\"slider\"`, as well as native `<progress>` and `<meter>` elements.",
    "Skips custom PascalCase widget primitives, elements with JSX prop spreads, hidden elements, native `<input>`/`<select>`/`<textarea>` elements (owned by `@sarj/require-field-accessible-name`), elements with `aria-label`/`aria-labelledby`/`title`, and native `<progress>`/`<meter>` elements with an `id` or enclosing `<label>`.",
    "No autofix is provided because choosing an accurate widget name or linking an existing heading/label `id` requires author intent.",
  ],
  examples: [
    {
      id: "progressbar-missing-name",
      scenarioId: "progressbar",
      title: "Report a role=\"progressbar\" without an accessible name",
      outcome: "match",
      files: [
        {
          path: "src/upload-bar.tsx",
          source: [
            "export function UploadBar({ percent }: { percent: number }) {",
            "  return (",
            '    <div aria-valuemax={100} aria-valuemin={0} aria-valuenow={percent} role="progressbar" />',
            "  );",
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/upload-bar.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "progressbar-with-aria-label",
      scenarioId: "progressbar",
      title: "Name a role=\"progressbar\" with aria-label",
      outcome: "no-match",
      files: [
        {
          path: "src/upload-bar.tsx",
          source: [
            "export function UploadBar({ percent }: { percent: number }) {",
            "  return (",
            '    <div aria-label="Upload progress" aria-valuemax={100} aria-valuemin={0} aria-valuenow={percent} role="progressbar" />',
            "  );",
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/upload-bar.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "listbox-missing-name",
      scenarioId: "listbox",
      title: "Report a role=\"listbox\" without an accessible name",
      outcome: "match",
      files: [
        {
          path: "src/country-list.tsx",
          source: [
            "export function CountryList() {",
            "  return (",
            '    <ul role="listbox">',
            '      <li role="option">Saudi Arabia</li>',
            "    </ul>",
            "  );",
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/country-list.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "listbox-with-aria-labelledby",
      scenarioId: "listbox",
      title: "Name a role=\"listbox\" via aria-labelledby",
      outcome: "no-match",
      files: [
        {
          path: "src/country-list.tsx",
          source: [
            "export function CountryList() {",
            "  return (",
            "    <div>",
            '      <span id="country-label">Country</span>',
            '      <ul aria-labelledby="country-label" role="listbox">',
            '        <li role="option">Saudi Arabia</li>',
            "      </ul>",
            "    </div>",
            "  );",
            "}",
          ].join("\n"),
        },
      ],
      focusPath: "src/country-list.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
