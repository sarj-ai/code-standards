/** @fileoverview prefer-react-state-machine — documentation and executable examples for `@sarj/prefer-react-state-machine`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_REACT_STATE_MACHINE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Model coupled boolean, status-union, and nullable useState lifecycle hooks as one discriminated state union.",
  rationale:
    "Storing a component's lifecycle across separate boolean flags, finite-union status hooks, and nullable payload hooks (`isOpen` + `selectedItem`, `status` + `error`, or `isConnecting` + `isConnected` + `details`) permits impossible combinations such as `isOpen: true` with `selectedItem: null` or `status: 'error'` with `error: null`.",
  remediation:
    "Collapse the coupled hooks into a single discriminated union stored in `useState<State>(...)` or `useReducer`, where each variant carries only the fields valid in that phase.",
  category: "correctness",
  limitations: [
    "Inspects top-level `const [value, setValue] = useState(...)` hooks in a React component or custom hook initialized to a boolean literal, `null`, `undefined`, no argument, or a finite string-literal union.",
    "Reports connected clusters of 3+ coupled hooks (with at least one boolean or status-union hook and at least two toggling hooks) as well as coupled 2-slot `(boolean | status-union, nullable)` pairs where both hooks toggle across at least two distinct transition handlers.",
    "Independent UI toggles, single one-shot reset handlers, test files, and generated files are excluded.",
  ],
  examples: [
    {
      id: "coupled-connection-hooks",
      title: "Separate boolean and nullable hooks encode an implicit connection state machine",
      outcome: "match",
      files: [
        {
          path: "src/voice-panel.tsx",
          source:
            "import { useState } from 'react';\n" +
            "export function VoicePanel() {\n" +
            "  const [isConnecting, setIsConnecting] = useState(false);\n" +
            "  const [isConnected, setIsConnected] = useState(false);\n" +
            "  const [details, setDetails] = useState<string | null>(null);\n" +
            "  const connect = async () => {\n" +
            "    setIsConnecting(true);\n" +
            "    setDetails('token');\n" +
            "    setIsConnected(true);\n" +
            "    setIsConnecting(false);\n" +
            "  };\n" +
            "  const disconnect = () => {\n" +
            "    setIsConnected(false);\n" +
            "    setDetails(null);\n" +
            "  };\n" +
            "  return <button onClick={isConnected ? disconnect : connect}>{isConnecting ? '...' : (details ?? 'idle')}</button>;\n" +
            "}\n",
        },
      ],
      focusPath: "src/voice-panel.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "coupled-two-slot-dialog-hooks",
      scenarioId: "two-slot-dialog",
      title: "Coupled isOpen boolean and nullable selectedItem hook allow illegal dialog states",
      outcome: "match",
      files: [
        {
          path: "src/item-dialog.tsx",
          source:
            "import { useState } from 'react';\n" +
            "export function ItemDialog() {\n" +
            "  const [isOpen, setIsOpen] = useState(false);\n" +
            "  const [selectedItem, setSelectedItem] = useState<string | null>(null);\n" +
            "  const openFor = (item: string) => {\n" +
            "    setIsOpen(true);\n" +
            "    setSelectedItem(item);\n" +
            "  };\n" +
            "  const close = () => {\n" +
            "    setIsOpen(false);\n" +
            "    setSelectedItem(null);\n" +
            "  };\n" +
            "  return <button onClick={isOpen ? close : () => openFor('a')}>{selectedItem ?? 'none'}</button>;\n" +
            "}\n",
        },
      ],
      focusPath: "src/item-dialog.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "discriminated-two-slot-dialog-state",
      scenarioId: "two-slot-dialog",
      title: "Single dialog state union carries selectedItem only when open",
      outcome: "no-match",
      files: [
        {
          path: "src/item-dialog.tsx",
          source:
            "import { useState } from 'react';\n" +
            "type DialogState = { kind: 'closed' } | { kind: 'open'; selectedItem: string };\n" +
            "export function ItemDialog() {\n" +
            "  const [dialog, setDialog] = useState<DialogState>({ kind: 'closed' });\n" +
            "  const openFor = (selectedItem: string) => setDialog({ kind: 'open', selectedItem });\n" +
            "  const close = () => setDialog({ kind: 'closed' });\n" +
            "  return <button onClick={dialog.kind === 'open' ? close : () => openFor('a')}>{dialog.kind === 'open' ? dialog.selectedItem : 'none'}</button>;\n" +
            "}\n",
        },
      ],
      focusPath: "src/item-dialog.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "discriminated-connection-state",
      title: "One discriminated union makes impossible connection states unrepresentable",
      outcome: "no-match",
      files: [
        {
          path: "src/voice-panel.tsx",
          source:
            "import { useState } from 'react';\n" +
            "type ConnectionState = { kind: 'idle' } | { kind: 'connecting' } | { kind: 'connected'; details: string };\n" +
            "export function VoicePanel() {\n" +
            "  const [state, setState] = useState<ConnectionState>({ kind: 'idle' });\n" +
            "  const connect = () => { setState({ kind: 'connecting' }); setState({ kind: 'connected', details: 'token' }); };\n" +
            "  const disconnect = () => { setState({ kind: 'idle' }); };\n" +
            "  return <button onClick={state.kind === 'connected' ? disconnect : connect}>{state.kind === 'connected' ? state.details : state.kind}</button>;\n" +
            "}\n",
        },
      ],
      focusPath: "src/voice-panel.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
