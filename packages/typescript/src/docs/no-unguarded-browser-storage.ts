/** @fileoverview no-unguarded-browser-storage — the documentation and executable examples of `@sarj/no-unguarded-browser-storage`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNGUARDED_BROWSER_STORAGE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Handle browser storage that is blocked or full where you read or write it.",
  rationale:
    "`localStorage` and `sessionStorage` throw a `SecurityError` when the browser blocks site data, and `setItem` throws a `QuotaExceededError` when storage is full. An uncaught error in a render or an effect replaces the page with an error screen, and one in a click handler stops the handler, so the action after the write never happens.",
  remediation:
    "Wrap the access in `try`. In `catch`, go on with the default value, or keep the value in memory. When the user expects the value to be kept, say that it was not saved. Put the access into one small helper when several places need it.",
  category: "correctness",
  requiresTypeInformation: false,
  autofix: "none",
  limitations: [
    "Reads one file. An exported function that returns a value is reported even if every caller in other files catches the error. An exported function without a result is not reported, because it can only report the failure by throwing.",
    "Follows a private function to its calls in the same file. A function that is put into an object, returned, chosen by a condition, declared with a type annotation or passed to an unknown function is not reported, and neither are class methods.",
    "Does not report async functions and promise handlers, whose errors become rejections.",
    "Accepts every `catch`, also one that throws the error again, and does not understand a check that storage is available.",
    "Recognizes the methods of `localStorage` and `sessionStorage` and `Object.keys`, `values` and `entries` on them. Property access such as `localStorage.theme` or `localStorage.length` and storage kept in a variable are not recognized.",
    "Takes a function named like a component or a hook, and a callback passed to one, as run by React, so a custom hook that catches the error is still reported.",
    "Reports the first access of each function.",
  ],
  examples: [
    {
      id: "blocked-storage-keeps-the-default",
      title: "A blocked read falls back to the default",
      outcome: "no-match",
      files: [
        {
          path: "theme.tsx",
          source: `function readTheme() {
  try {
    return localStorage.getItem("theme") ?? "light";
  } catch {
    return "light";
  }
}

export function ThemeName() {
  const [theme] = useState(readTheme);
  return <p>{theme}</p>;
}
`,
        },
      ],
      focusPath: "theme.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "blocked-storage-breaks-the-page",
      title: "A blocked read breaks the first render",
      outcome: "match",
      files: [
        {
          path: "theme.tsx",
          source: `export function ThemeName() {
  const [theme] = useState(() => localStorage.getItem("theme") ?? "light");
  return <p>{theme}</p>;
}
`,
        },
      ],
      focusPath: "theme.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
