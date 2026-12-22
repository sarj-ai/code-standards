import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/prefer-react-state-machine.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, typed } from "./_tester.js";

ruleTester().run(
  "prefer-react-state-machine",
  rule,
  typed({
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
        filename: "src/two-booleans-no-payload.tsx",
        code: `
          import { useState } from "react";
          export function Toggles() {
            const [showGrid, setShowGrid] = useState(false);
            const [showLabels, setShowLabels] = useState(false);
            const showAll = () => { setShowGrid(true); setShowLabels(true); };
            const hideAll = () => { setShowGrid(false); setShowLabels(false); };
            return String(showGrid) + String(showLabels) + showAll.name + hideAll.name;
          }
        `,
      },
      {
        filename: "src/one-transition-two-slots.tsx",
        code: `
          import { useState } from "react";
          export function ResetOnly() {
            const [isOpen, setIsOpen] = useState(false);
            const [selected, setSelected] = useState<string | null>(null);
            const open = () => setIsOpen(true);
            const pick = (id: string) => setSelected(id);
            const reset = () => { setIsOpen(false); setSelected(null); };
            return String(isOpen) + String(selected) + open.name + pick.name + reset.name;
          }
        `,
      },
      {
        filename: "src/updater-negates-a-prop.tsx",
        code: `
          import { useState } from "react";
          export function ItemDialog({ disabled }: { disabled: boolean }) {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const openFor = (item: string) => {
              setIsOpen((_previous) => !disabled);
              setSelectedItem(item);
            };
            const close = () => { setIsOpen(false); setSelectedItem(null); };
            return String(isOpen) + String(selectedItem) + openFor.name + close.name;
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
      {
        filename: "src/sync-save.tsx",
        code: `
          import { useState } from "react";
          export function SyncSave({ save }: { save: () => void }) {
            const [saving, setSaving] = useState(false);
            const [error, setError] = useState<string | null>(null);
            const submit = () => {
              setSaving(true);
              setError(null);
              save();
              setSaving(false);
            };
            return String(saving) + String(error) + submit.name;
          }
        `,
      },
      {
        filename: "src/async-settle-only.tsx",
        code: `
          import { useState } from "react";
          export function Picker({ load }: { load: () => Promise<string> }) {
            const [loading, setLoading] = useState(false);
            const [picked, setPicked] = useState<string | null>(null);
            const pick = async () => {
              setLoading(true);
              const value = await load();
              setLoading(false);
              setPicked(value);
            };
            return String(loading) + String(picked) + pick.name;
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
      {
        filename: "src/two-slot-dialog.tsx",
        code: `
          import { useState } from "react";
          export function ItemDialog() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const openFor = (item: string) => { setIsOpen(true); setSelectedItem(item); };
            const close = () => { setIsOpen(false); setSelectedItem(null); };
            return String(isOpen) + String(selectedItem) + openFor.name + close.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/two-slot-loading-error.tsx",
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
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/two-slot-functional-toggle.tsx",
        code: `
          import { useState } from "react";
          export function ItemDialog() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const toggleFor = (item: string) => {
              setIsOpen((previous) => !previous);
              setSelectedItem(isOpen ? null : item);
            };
            const close = () => { setIsOpen(false); setSelectedItem(null); };
            return String(isOpen) + String(selectedItem) + toggleFor.name + close.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/status-union-nullable-payload.tsx",
        code: `
          import { useState } from "react";
          export function Fetcher() {
            const [status, setStatus] = useState<"idle" | "loading" | "error">("idle");
            const [error, setError] = useState<string | null>(null);
            const start = () => { setStatus("loading"); setError(null); };
            const fail = (msg: string) => { setStatus("error"); setError(msg); };
            return status + String(error) + start.name + fail.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/status-alias-nullable-payload.tsx",
        code: `
          import { useState } from "react";
          type EditorMode = "create" | "edit";
          export function Editor() {
            const [mode, setMode] = useState<EditorMode>("create");
            const [editingItem, setEditingItem] = useState<string | null>(null);
            const startCreate = () => { setMode("create"); setEditingItem(null); };
            const startEdit = (item: string) => { setMode("edit"); setEditingItem(item); };
            return mode + String(editingItem) + startCreate.name + startEdit.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/async-one-handler.tsx",
        code: `
          import { useState } from "react";
          export function RevokeDialog({ revoke }: { revoke: () => Promise<boolean> }) {
            const [pending, setPending] = useState(false);
            const [error, setError] = useState<string | null>(null);
            const confirm = async () => {
              setPending(true);
              setError(null);
              const ok = await revoke();
              setPending(false);
              if (!ok) setError("Could not revoke the key.");
            };
            return String(pending) + String(error) + confirm.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/async-try-finally.tsx",
        code: `
          import { useState } from "react";
          export function Transcriber({ run }: { run: () => Promise<string> }) {
            const [busy, setBusy] = useState(false);
            const [result, setResult] = useState<string | null>(null);
            const start = async () => {
              setBusy(true);
              setResult(null);
              try {
                setResult(await run());
              } finally {
                setBusy(false);
              }
            };
            return String(busy) + String(result) + start.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
    ],
  }),
);

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["prefer-react-state-machine"])).resolves.toBeGreaterThan(0);
});
