/** @fileoverview no-copied-before-clipboard-write — the documentation and executable examples of `@sarj/no-copied-before-clipboard-write`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_COPIED_BEFORE_CLIPBOARD_WRITE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Show that something was copied only after the clipboard write succeeded.",
  rationale:
    "The browser can refuse a clipboard write: the permission is missing, the page lost the focus, or it runs in a frame without `clipboard-write`. When the code doesn't wait for the answer, the user still reads \"Copied\" and then pastes whatever was in the clipboard before, for example another account number.",
  remediation:
    "Await the write in `try` and show the success inside `try` after `await`. In `catch`, show an error or the text to copy by hand. Leave out the `?.` after `navigator.clipboard`: without a secure context it skips the copy, and nothing throws.",
  category: "correctness",
  limitations: [
    "Reports `navigator.clipboard.writeText()` or `write()` as a statement that nobody waits for: plain, with `void`, inside `fireAndForget()`, inside a `try` block, or with a `.catch()` that does nothing, only logs, or only shows an error notice without reverting the optimistic copied state. The success must stand in the same block, `switch` case, or after that `try`. A success in another branch, such as after an `if` around the write, is missed.",
    "Also reports a refusal that is swallowed before the success: an awaited write with such a `.catch()` or in a `try` whose `catch` only logs or shows an error notice without exiting or recovering, `.catch(() => {}).then(() => setCopied(true))` (including `return` statements and expression-bodied arrows), explicit \"copied\" feedback in `.finally()` (including `.finally().catch()`) or `try`/`finally` without a recovering `catch`, and any non-error notice in a clipboard-only `try`/`finally` or `.finally()` whose `catch` is absent or silent. An awaited `navigator.clipboard?.writeText()` is not reported.",
    "A success is a `set...` call (excluding timers like `setTimeout`) or a direct toast, notification, snackbar or message UI call with the word \"copied\" in its name, text or key, in English or Arabic (including passive `نُسخ`/`نُسخت`). Words like \"success\", \"done\" and \"saved\" count only when the enclosing function does nothing else that they could be about. Non-claiming resets such as `setCopied(false)`, `setCopied(\"idle\")`, `setState({ copied: false })`, `setCopied(Status.IDLE)`, resetting updater functions, dismissal/update/error/warning notices, non-UI messaging (`postMessage`, `sendMessage`), and text saying it was not copied don't count.",
    "A function of the same file that only does the write counts as the write. An imported one is not followed, so moving it to another file silences the rule.",
    "Works without type information. A `navigator` that is a parameter, an import or a local is skipped. Generated files, tests and stories are excluded.",
  ],
  references: ["https://developer.mozilla.org/en-US/docs/Web/API/Clipboard/writeText"],
  examples: [
    {
      id: "copied-too-early",
      scenarioId: "copy",
      title: "Copied appears although the write may fail",
      outcome: "match",
      files: [
        {
          path: "src/copy-button.tsx",
          source: "import { useState } from \"react\";\n\nexport function CopyButton({ value }) {\n  const [copied, setCopied] = useState(false);\n  const copy = () => {\n    navigator.clipboard.writeText(value);\n    setCopied(true);\n  };\n  return <button onClick={copy}>{copied ? \"Copied\" : \"Copy\"}</button>;\n}",
        },
      ],
      focusPath: "src/copy-button.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "copied-after-write",
      scenarioId: "copy",
      title: "Copied appears after the write, and a refusal is shown",
      outcome: "no-match",
      files: [
        {
          path: "src/copy-button.tsx",
          source: "import { useState } from \"react\";\n\nexport function CopyButton({ value }) {\n  const [label, setLabel] = useState(\"Copy\");\n  const copy = async () => {\n    try {\n      await navigator.clipboard.writeText(value);\n      setLabel(\"Copied\");\n    } catch {\n      setLabel(`Copy by hand: ${value}`);\n    }\n  };\n  return <button onClick={() => { void copy(); }}>{label}</button>;\n}",
        },
      ],
      focusPath: "src/copy-button.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
