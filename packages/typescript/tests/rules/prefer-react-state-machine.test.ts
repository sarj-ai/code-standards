import rule from "../../src/rules/prefer-react-state-machine.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("prefer-react-state-machine", rule, {
  valid: [
    {
      filename: "src/voice.tsx",
      code: `
        import { useState } from "react";
        type State = { kind: "idle" } | { kind: "connecting" } | { kind: "connected"; details: string };
        export function Voice() {
          const [state, setState] = useState<State>({ kind: "idle" });
          const connect = () => setState({ kind: "connected", details: "ok" });
          const disconnect = () => setState({ kind: "idle" });
          return state.kind === "connected" ? state.details : connect.name + disconnect.name;
        }
      `,
    },
    {
      filename: "src/independent-toggles.tsx",
      code: `
        import { useState } from "react";
        export function Filters() {
          const [showArchived, setShowArchived] = useState(false);
          const [showPinned, setShowPinned] = useState(false);
          const [selectedId, setSelectedId] = useState<string | null>(null);
          const toggleArchived = () => setShowArchived((v) => !v);
          const togglePinned = () => setShowPinned((v) => !v);
          const pick = (id: string) => setSelectedId(id);
          return String(showArchived) + String(showPinned) + String(selectedId) + toggleArchived.name + togglePinned.name + pick.name;
        }
      `,
    },
    {
      filename: "src/single-reset.tsx",
      code: `
        import { useState } from "react";
        export function Form() {
          const [dirty, setDirty] = useState(false);
          const [open, setOpen] = useState(false);
          const [selected, setSelected] = useState<string | null>(null);
          const resetAll = () => {
            setDirty(false);
            setOpen(false);
            setSelected(null);
          };
          return String(dirty) + String(open) + String(selected) + resetAll.name;
        }
      `,
    },
    {
      filename: "src/two-hooks-only.tsx",
      code: `
        import { useState } from "react";
        export function Loader() {
          const [loading, setLoading] = useState(false);
          const [error, setError] = useState<string | null>(null);
          const start = () => { setLoading(true); setError(null); };
          const fail = (msg: string) => { setLoading(false); setError(msg); };
          return String(loading) + String(error) + start.name + fail.name;
        }
      `,
    },
    {
      filename: "src/voice.test.tsx",
      code: `
        import { useState } from "react";
        export function VoiceFixture() {
          const [isConnecting, setIsConnecting] = useState(false);
          const [isConnected, setIsConnected] = useState(false);
          const [details, setDetails] = useState<string | null>(null);
          const connect = () => { setIsConnecting(true); setIsConnected(true); setIsConnecting(false); };
          const disconnect = () => { setIsConnected(false); setDetails(null); };
          return String(isConnecting) + String(isConnected) + String(details) + connect.name + disconnect.name;
        }
      `,
    },
  ],
  invalid: [
    {
      filename: "src/voice.tsx",
      code: `
        import { useState } from "react";
        export function Voice() {
          const [isConnecting, setIsConnecting] = useState(false);
          const [isConnected, setIsConnected] = useState(false);
          const [details, setDetails] = useState<string | null>(null);
          const connect = () => {
            setIsConnecting(true);
            setDetails("token");
            setIsConnected(true);
            setIsConnecting(false);
          };
          const disconnect = () => {
            setIsConnected(false);
            setDetails(null);
          };
          return String(isConnecting) + String(isConnected) + String(details) + connect.name + disconnect.name;
        }
      `,
      errors: [{ messageId: "preferReactStateMachine" }],
    },
    {
      filename: "src/async-fetch.tsx",
      code: `
        import { useState } from "react";
        export function Panel() {
          const [loading, setLoading] = useState(false);
          const [error, setError] = useState<string | null>(null);
          const [data, setData] = useState<string | null>(null);
          const start = () => {
            setLoading(true);
            setError(null);
          };
          const finish = (value: string) => {
            setLoading(false);
            setData(value);
          };
          const fail = (message: string) => {
            setLoading(false);
            setError(message);
            setData(null);
          };
          return String(loading) + String(error) + String(data) + start.name + finish.name + fail.name;
        }
      `,
      errors: [{ messageId: "preferReactStateMachine" }],
    },
  ],
});
