/** @fileoverview prefer-react-state-machine — documentation and executable examples for `@sarj/prefer-react-state-machine`. */

import type { RuleDocumentation } from "../documentation.js";

export const PREFER_REACT_STATE_MACHINE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Model coupled boolean and nullable useState lifecycle hooks as one discriminated state union.",
  rationale:
    "Storing a component's lifecycle across separate boolean flags and nullable payload hooks (`isConnecting`, `isConnected`, `details`, `error`) permits impossible combinations such as `isConnected: true` with `details: null` or `isConnecting: true` with `isConnected: true`.",
  remediation:
    "Collapse the coupled hooks into a single discriminated union stored in `useState<State>(...)` or `useReducer`, where each variant carries only the fields valid in that phase.",
  category: "correctness",
  limitations: [
    "Inspects top-level `const [value, setValue] = useState(...)` hooks in a React component or custom hook initialized to a boolean literal, `null`, `undefined`, or no argument.",
    "Reports a connected cluster of 3+ coupled hooks only when at least one is boolean, at least two toggle between active and inactive values, and the cluster shares at least two distinct transition functions/handlers.",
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
