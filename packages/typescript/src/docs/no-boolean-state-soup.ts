/** @fileoverview no-boolean-state-soup — the documentation and executable examples of `@sarj/no-boolean-state-soup`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_BOOLEAN_STATE_SOUP_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Consolidate four or more boolean useState flags that change together into a discriminated union or reducer.",
  rationale: "Separate boolean useState flags that belong to one workflow create 2^N combinations where impossible states (such as loading and succeeded simultaneously) can occur and drift out of sync across handlers.",
  remediation: "Replace overlapping boolean flags with a single discriminated-union state (`{ kind: 'idle' } | { kind: 'submitting' } | ...`), `useReducer`, or `useActionState`.",
  category: "maintainability",
  limitations: [
    "Counts top-level `useState(true)`, `useState(false)`, and `useState<boolean>(...)` calls per component or hook function, with a configurable threshold (`max`, default 4).",
    "Flags that no function changes together are taken for unrelated toggles: a component is reported only if one function writes two of its flags, at least one of them to something other than its first value. Closing several flags together is a reset and links nothing. Writes in a nested callback belong to that callback.",
    "Two flags whose setters are handed to other code or never used count as linked, because their writes are not visible here.",
    "Exclusive flags that separate buttons or callbacks set, such as three dialogs or `onSuccess` and `onError`, are missed. Two linked flags are enough for a report that lists all flags of the component.",
  ],
  examples: [
    {
      id: "discriminated-union-state",
      title: "Model workflow phases with a discriminated union",
      outcome: "no-match",
      files: [
        {
          path: "src/components/clone-voice-button.tsx",
          source: "import { useState } from 'react';\n\ntype ClonePhase = { kind: 'closed' } | { kind: 'editing' } | { kind: 'submitting' } | { kind: 'done' };\n\nexport function CloneVoiceButton() {\n  const [phase, setPhase] = useState<ClonePhase>({ kind: 'closed' });\n  return <button type=\"button\" onClick={() => setPhase({ kind: 'editing' })}>{phase.kind}</button>;\n}\n",
        },
      ],
      focusPath: "src/components/clone-voice-button.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "four-boolean-flags",
      title: "Do not stack four or more boolean useState flags for one workflow",
      outcome: "match",
      files: [
        {
          path: "src/components/clone-voice-button.tsx",
          source: "import { useState } from 'react';\n\nexport function CloneVoiceButton() {\n  const [open, setOpen] = useState(false);\n  const [isRecording, setIsRecording] = useState(false);\n  const [isSubmitting, setIsSubmitting] = useState(false);\n  const [isConfirming, setIsConfirming] = useState(false);\n  return <div data-open={open} data-rec={isRecording} data-sub={isSubmitting} data-conf={isConfirming} />;\n}\n",
        },
      ],
      focusPath: "src/components/clone-voice-button.tsx",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
