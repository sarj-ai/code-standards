/** @fileoverview no-filler-toast — the documentation and executable examples of `@sarj/no-filler-toast`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_FILLER_TOAST_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Name what happened in a toast title, without a bare status word or \"successfully\".",
  rationale:
    "A toast is on screen for a few seconds and its title is what people read. \"Success\" says nothing about which action worked, so the fact moves to the smaller description. \"Successfully\" after \"deleted\" or \"saved\" adds a word and no information, because the action would not be reported as deleted otherwise.",
  remediation:
    "Make the fact the title: `toast(\"Variable deleted\")`, `toast.error(\"Could not delete the variable\", { description: reason })`. Keep a description only when it adds something, such as the reason or the next step. The editor suggestions move a fixed description into the title and drop \"successfully\". They are not autofixes, because tests assert these texts and a title and a description can both need rewording.",
  category: "maintainability",
  limitations: [
    "Only `toast` from `sonner` and the default export of `react-hot-toast` are followed, called directly or through `success`, `error`, `info`, `warning` or `message`. A project wrapper is not.",
    "\"Successfully\" is reported in the title and description of a toast, and in the text of a property whose name starts with `success`, which is where mutation hooks keep their message.",
    "Not reported: \"successfully\" after a verb that leaves the outcome open, such as \"completed\" or \"tested\", and in a text with a condition, a contrast or more than one clause.",
    "Only English texts are read. A title from a variable or a function call is not followed.",
  ],
  examples: [
    {
      id: "accepts-fact-as-title",
      title: "The title says what happened",
      outcome: "no-match",
      files: [{
        path: "delete-variable.ts",
        source: `import { toast } from "sonner";

export function report(error: string | null) {
  if (error === null) toast("Variable deleted");
  else toast.error("Could not delete the variable", { description: error });
}
`,
      }],
      focusPath: "delete-variable.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-status-title",
      title: "A status word as the title, and a filler adverb",
      outcome: "match",
      files: [{
        path: "delete-variable.ts",
        source: `import { toast } from "sonner";

export function report() {
  toast("Success", { description: "Variable deleted successfully" });
}
`,
      }],
      focusPath: "delete-variable.ts",
      expectedCount: 2,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
