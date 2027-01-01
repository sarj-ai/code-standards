/** @fileoverview require-announced-action-error — the documentation and executable examples of `@sarj/require-announced-action-error`. */

import type { RuleDocumentation } from "../documentation.js";

export const REQUIRE_ANNOUNCED_ACTION_ERROR_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Require an error that appears after an action to be announced.",
  rationale:
    "Someone presses a button, the action fails, and the error appears in a plain paragraph. A screen reader reads what has the focus, and the focus is still on the button, so it says nothing. The person waits, or believes that it worked. WCAG 4.1.3 asks for such messages to be announced.",
  remediation:
    "Show the error in the project's Alert or FieldError when it has one. Otherwise put `role=\"alert\"` on the element, or keep an empty element with that role in the page and put the text into it. If the error belongs to one field, tie it to that field with `aria-describedby` and `aria-invalid`, and move the focus there on submit. Don't move it when the user leaves the field, because that can trap someone who uses the keyboard. In a table, put the alert inside the cell, not on it. Do not put the role on the whole form, because all of it would be read.",
  category: "correctness",
  limitations: [
    "The text must appear on a condition: `{error && <p>{error}</p>}` or `{error ? <p>{error}</p> : null}`, in a native or `motion` element of the component that holds the state. An element that is always there, one that swaps with other content, an early return and a text inside `.map()` are not reported.",
    "Only `useState` and `useActionState` are read, also through constants made from them. An error that comes as a prop, from another hook or from `useMutation` is not seen, because this file does not show what sets it. Moving the text to another component therefore silences the rule.",
    "Something the user does must set the state: a click, a submit, a key press, a picked file or a form action. The rule follows local functions, `useCallback`, `handleSubmit`, transitions, timers and promise callbacks. It stays silent when an effect, the render, an unknown hook or a component that gets the setter can also set it, or when the user's typing sets the error.",
    "An error is recognized by its data: each value is set in a `catch` or its text speaks of an error, the condition asks for a member such as `\"failed\"` or `.error`, or the name of the state says so. The words are English. A state that also holds a success is only read through such a condition. A choice of the user does not count, such as a tab named \"failed\" or a picked row: a handler that stores its own parameter, switches the state, or sets a state without an error name to a fixed value. So an error that a component hands straight to such a handler is missed.",
    "The rule stays silent when the element, something around it or a component of this file around it has the role `alert`, `status` or `log`, `aria-live`, a computed role, a spread or `<output>`, when another such region shows the state, and when a component around it has a name such as Alert, Notice or Toast, or such a component gets the state. It doesn't check whether an `aria-live` region is there before its text, or whether a `role=\"alert\"` around a whole form is too large.",
    "It is also silent when the element has an `id`, a ref, `autoFocus`, a dialog role or a component with children in it, when it is hidden from screen readers, and when a function that sets or reads the state moves the focus or calls a toast or `announce`. An `id` without an `aria-describedby`, and a toast on only one of several paths, are not noticed. Neither is a toast or a focus move that happens only on success. Only common names of toast functions are known, so a toast behind a helper with another name is not seen. Neither is a `<Modal open={Boolean(error)}>` around the error, or a second state with the same text in a live region.",
    "Data with an error in its name, such as `errorDetails` or `errorRate`, is taken for an error when it is loaded after a click or picked through a call such as `errors.find()`.",
    "W3C technique ARIA19 prefers a container with `role=\"alert\"` that is in the page before its text, and that is the safer form. An alert that is added together with its text usually works in current browsers, but not in every combination with a screen reader, so the rule accepts both.",
    "Generated files, tests and stories are excluded.",
  ],
  examples: [
    {
      id: "silent-error",
      scenarioId: "save",
      title: "Nothing announces that saving failed",
      outcome: "match",
      files: [
        {
          path: "src/save-number.tsx",
          source: "import { useState } from \"react\";\n\nexport function SaveNumber({ save }) {\n  const [error, setError] = useState(null);\n  const submit = async () => {\n    setError(null);\n    const result = await save();\n    if (!result.ok) setError(result.reason);\n  };\n  return (\n    <div>\n      <button onClick={submit}>Save</button>\n      {error ? <p className=\"text-red-700\">{error}</p> : null}\n    </div>\n  );\n}",
        },
      ],
      focusPath: "src/save-number.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "announced-error",
      scenarioId: "save",
      title: "An alert is usually read when it appears",
      outcome: "no-match",
      files: [
        {
          path: "src/save-number.tsx",
          source: "import { useState } from \"react\";\n\nexport function SaveNumber({ save }) {\n  const [error, setError] = useState(null);\n  const submit = async () => {\n    setError(null);\n    const result = await save();\n    if (!result.ok) setError(result.reason);\n  };\n  return (\n    <div>\n      <button onClick={submit}>Save</button>\n      {error ? <p className=\"text-red-700\" role=\"alert\">{error}</p> : null}\n    </div>\n  );\n}",
        },
      ],
      focusPath: "src/save-number.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
