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
      {
        filename: "src/early-return-guards.tsx",
        code: `
          import { useState } from "react";
          type StreamStatus = "idle" | "connecting" | "listening";
          type Frame =
            | { readonly kind: "ready" }
            | { readonly kind: "done" }
            | { readonly kind: "first_text"; readonly elapsedMs: number }
            | { readonly kind: "finalized"; readonly elapsedMs: number };
          export function useStreamTelemetry() {
            const [status, setStatus] = useState<StreamStatus>("idle");
            const [firstTextMs, setFirstTextMs] = useState<number | null>(null);
            const [finalizationMs, setFinalizationMs] = useState<number | null>(null);
            const start = () => {
              setStatus("connecting");
              setFirstTextMs(null);
              setFinalizationMs(null);
            };
            const handleFrame = (frame: Frame) => {
              if (frame.kind === "ready") {
                setStatus("listening");
                return;
              }
              if (frame.kind === "done") {
                setStatus("idle");
                return;
              }
              if (frame.kind === "first_text") {
                setFirstTextMs(frame.elapsedMs);
                return;
              }
              setFinalizationMs(frame.elapsedMs);
            };
            return { status, firstTextMs, finalizationMs, start, handleFrame };
          }
        `,
      },
      {
        filename: "src/if-else-mutually-exclusive.tsx",
        code: `
          import { useState } from "react";
          export function SplitBranches() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const dispatch = (item: string | null) => {
              if (item === null) {
                setIsOpen(true);
              } else {
                setSelectedItem(item);
              }
            };
            return String(isOpen) + String(selectedItem) + reset.name + dispatch.name;
          }
        `,
      },
      {
        filename: "src/conditional-mutually-exclusive.tsx",
        code: `
          import { useState } from "react";
          export function TernaryDispatch() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const dispatch = (item: string | null) =>
              item === null ? setIsOpen(true) : setSelectedItem(item);
            return String(isOpen) + String(selectedItem) + reset.name + dispatch.name;
          }
        `,
      },
      {
        filename: "src/switch-non-fallthrough.tsx",
        code: `
          import { useState } from "react";
          type Event = { kind: "open" } | { kind: "pick"; item: string };
          export function SwitchDispatch() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onEvent = (event: Event) => {
              switch (event.kind) {
                case "open":
                  setIsOpen(true);
                  break;
                case "pick":
                  setSelectedItem(event.item);
                  break;
              }
            };
            return String(isOpen) + String(selectedItem) + reset.name + onEvent.name;
          }
        `,
      },
      {
        filename: "src/non-lazy-async-initializer.tsx",
        code: `
          import { useState } from "react";
          export function AsyncInit() {
            const [asyncFlag, setAsyncFlag] = useState<Promise<boolean> | boolean>(async () => false);
            const [selectedItem, setSelectedItem] = useState<string | null>(() => null);
            const open = (item: string) => { setAsyncFlag(true); setSelectedItem(item); };
            const close = () => { setAsyncFlag(false); setSelectedItem(null); };
            return String(asyncFlag) + String(selectedItem) + open.name + close.name;
          }
        `,
      },
      {
        filename: "src/non-lazy-generator-initializer.tsx",
        code: `
          import { useState } from "react";
          export function GeneratorInit() {
            const [genFlag, setGenFlag] = useState<Generator<never, boolean> | boolean>(function* () { return false; });
            const [selectedItem, setSelectedItem] = useState<string | null>(() => null);
            const open = (item: string) => { setGenFlag(true); setSelectedItem(item); };
            const close = () => { setGenFlag(false); setSelectedItem(null); };
            return String(genFlag) + String(selectedItem) + open.name + close.name;
          }
        `,
      },
      {
        filename: "src/non-lazy-parameterized-and-multi-stmt-initializers.tsx",
        code: `
          import { useState } from "react";
          export function ParameterizedAndMultiStmtInit() {
            const [paramFlag, setParamFlag] = useState<((seed: number) => boolean) | boolean>((_seed: number) => false);
            const [multiStmtFlag, setMultiStmtFlag] = useState(() => {
              return false;
              function helper() { return 1; }
            });
            const [nestedFn, setNestedFn] = useState<(() => boolean) | boolean>(() => () => false);
            const [selectedItem, setSelectedItem] = useState<string | null>(() => null);
            const open = (item: string) => {
              setParamFlag(true);
              setMultiStmtFlag(true);
              setNestedFn(true);
              setSelectedItem(item);
            };
            const close = () => {
              setParamFlag(false);
              setMultiStmtFlag(false);
              setNestedFn(false);
              setSelectedItem(null);
            };
            return String(paramFlag) + String(multiStmtFlag) + String(nestedFn) + String(selectedItem) + open.name + close.name;
          }
        `,
      },
      {
        filename: "src/discriminator-single-shared-site.tsx",
        code: `
          import { useState } from "react";
          type StreamStatus = "idle" | "connecting" | "listening";
          interface Frame {
            readonly kind: "ready" | "done" | "transcript";
            readonly firstTextMs: number | null;
            readonly finalizationMs: number | null;
          }
          export function useStreamTelemetry() {
            const [status, setStatus] = useState<StreamStatus>("idle");
            const [firstTextMs, setFirstTextMs] = useState<number | null>(null);
            const [finalizationMs, setFinalizationMs] = useState<number | null>(null);
            const start = () => {
              setStatus("connecting");
              setFirstTextMs(null);
              setFinalizationMs(null);
            };
            const handleFrame = (frame: Frame) => {
              if (frame.kind === "ready") {
                setStatus("listening");
                return;
              }
              if (frame.kind === "done") {
                setStatus("idle");
                return;
              }
              if (frame.firstTextMs !== null) {
                setFirstTextMs(frame.firstTextMs);
              }
              if (frame.finalizationMs !== null) {
                setFinalizationMs(frame.finalizationMs);
              }
            };
            return { status, firstTextMs, finalizationMs, start, handleFrame };
          }
        `,
      },
      {
        filename: "src/switch-exiting-with-default.tsx",
        code: `
          import { useState } from "react";
          type StreamStatus = "idle" | "connecting" | "listening";
          type Frame =
            | { readonly kind: "ready" }
            | { readonly kind: "done" }
            | { readonly kind: "first_text"; readonly elapsedMs: number }
            | { readonly kind: "finalized"; readonly elapsedMs: number };
          declare function notify(event: string): void;
          export function useStreamTelemetry() {
            const [status, setStatus] = useState<StreamStatus>("idle");
            const [firstTextMs, setFirstTextMs] = useState<number | null>(null);
            const [finalizationMs, setFinalizationMs] = useState<number | null>(null);
            const start = () => {
              setStatus("connecting");
              setFirstTextMs(null);
              setFinalizationMs(null);
            };
            const handleFrame = (frame: Frame) => {
              if (frame.kind === "ready" || frame.kind === "done") {
                setStatus(frame.kind === "ready" ? "listening" : "idle");
                switch (frame.kind) {
                  case "ready":
                  case "done":
                    notify(frame.kind);
                    return;
                  default:
                    notify("other");
                    return;
                }
              }
              if (frame.kind === "first_text") {
                setFirstTextMs(frame.elapsedMs);
                return;
              }
              setFinalizationMs(frame.elapsedMs);
            };
            return { status, firstTextMs, finalizationMs, start, handleFrame };
          }
        `,
      },
      {
        filename: "src/switch-intermediate-case-exits.tsx",
        code: `
          import { useState } from "react";
          export function IntermediateSwitchExit() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: "a" | "b" | "c", item: string) => {
              switch (kind) {
                case "a":
                  setIsOpen(true);
                case "b":
                  break;
                case "c":
                  setSelectedItem(item);
                  break;
              }
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
      },
      {
        filename: "src/switch-case-early-break-and-return-expr.tsx",
        code: `
          import { useState } from "react";
          export function SwitchCaseEarlyBreak() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: "x", item: string | null) => {
              switch (kind) {
                case "x":
                  if (item === null) {
                    setIsOpen(true);
                    break;
                  }
                  setSelectedItem(item);
                  break;
              }
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
      },
      {
        filename: "src/return-expression-and-throw-and-finally.tsx",
        code: `
          import { useState } from "react";
          export function ExitForms() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onReturnExpr = (flag: boolean, item: string) => {
              if (flag) return setIsOpen(true);
              setSelectedItem(item);
            };
            const onThrow = (flag: boolean, item: string) => {
              if (flag) {
                setIsOpen(true);
                throw new Error("stop");
              }
              setSelectedItem(item);
            };
            const onFinallyReturn = (item: string) => {
              try {
                setIsOpen(true);
              } finally {
                return;
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onReturnExpr.name + onThrow.name + onFinallyReturn.name;
          }
        `,
      },
      {
        filename: "src/switch-inner-loop-unlabeled-break-still-exits.tsx",
        code: `
          import { useState } from "react";
          export function InnerLoopUnlabeledBreak() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: string, items: readonly string[], item: string) => {
              if (kind.length > 0) {
                setIsOpen(true);
                switch (kind) {
                  case "a":
                    for (const entry of items) {
                      if (entry === item) break;
                    }
                    return;
                  default:
                    return;
                }
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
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
      {
        filename: "src/if-guard-without-return.tsx",
        code: `
          import { useState } from "react";
          export function GuardWithoutReturn() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const openFor = (item: string) => {
              if (item.length > 0) {
                setIsOpen(true);
              }
              setSelectedItem(item);
            };
            const close = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            return String(isOpen) + String(selectedItem) + openFor.name + close.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/switch-fallthrough.tsx",
        code: `
          import { useState } from "react";
          export function SwitchFallthrough() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const close = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: "open" | "pick", item: string) => {
              switch (kind) {
                case "open":
                  setIsOpen(true);
                case "pick":
                  setSelectedItem(item);
                  break;
              }
            };
            return String(isOpen) + String(selectedItem) + close.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/lazy-init-arrow-bool-and-nullable.tsx",
        code: `
          import { useState } from "react";
          export function DeleteDialog() {
            const [isOpen, setIsOpen] = useState(() => false);
            const [selectedItem, setSelectedItem] = useState<string | null>(() => null);
            const openFor = (item: string) => {
              setIsOpen(true);
              setSelectedItem(item);
            };
            const close = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            return String(isOpen) + String(selectedItem) + openFor.name + close.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/lazy-init-block-and-function-expression.tsx",
        code: `
          import { useState } from "react";
          type Status = "idle" | "loading" | "error";
          export function Loader() {
            const [status, setStatus] = useState<Status>(() => {
              return "idle";
            });
            const [error, setError] = useState<string | undefined>(function () {
              return undefined;
            });
            const start = () => {
              setStatus("loading");
              setError(undefined);
            };
            const fail = (message: string) => {
              setStatus("error");
              setError(message);
            };
            return status + String(error) + start.name + fail.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/lazy-init-implicit-undefined.tsx",
        code: `
          import { useState } from "react";
          export function ImplicitUndefinedInit() {
            const [isOpen, setIsOpen] = useState(() => false);
            const [selectedItem, setSelectedItem] = useState<string | undefined>(() => {
              return;
            });
            const openFor = (item: string) => {
              setIsOpen(true);
              setSelectedItem(item);
            };
            const close = () => {
              setIsOpen(false);
              setSelectedItem(undefined);
            };
            return String(isOpen) + String(selectedItem) + openFor.name + close.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/async-prior-await-guard.tsx",
        code: `
          import { useState } from "react";
          declare function confirmDecision(): Promise<boolean>;
          declare function submitDecision(): Promise<string | null>;
          export function ApprovalReview() {
            const [busy, setBusy] = useState(false);
            const [error, setError] = useState<string | null>(null);
            const respond = async () => {
              if (!(await confirmDecision())) return;
              setBusy(true);
              setError(null);
              let failure: string | null = null;
              try {
                failure = await submitDecision();
              } finally {
                setBusy(false);
              }
              setError(failure);
            };
            return String(busy) + String(error) + respond.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/async-multiple-awaits-after-write.tsx",
        code: `
          import { useState } from "react";
          declare function step1(): Promise<string>;
          declare function step2(): Promise<void>;
          export function TwoStageSubmit() {
            const [busy, setBusy] = useState(false);
            const [result, setResult] = useState<string | null>(null);
            const run = async () => {
              setBusy(true);
              setResult(null);
              const value = await step1();
              setBusy(false);
              setResult(value);
              await step2();
            };
            return String(busy) + String(result) + run.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/loop-enclosing-if-else.tsx",
        code: `
          import { useState } from "react";
          export function LoopDispatch() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const applyBatch = (items: readonly (string | null)[]) => {
              for (const item of items) {
                if (item === null) {
                  setIsOpen(true);
                } else {
                  setSelectedItem(item);
                }
              }
            };
            return String(isOpen) + String(selectedItem) + reset.name + applyBatch.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/switch-without-default-does-not-exit.tsx",
        code: `
          import { useState } from "react";
          export function SwitchMissingDefault() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: string, item: string) => {
              if (kind.length > 0) {
                setIsOpen(true);
                switch (kind) {
                  case "open":
                    return;
                }
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/switch-with-break-does-not-exit.tsx",
        code: `
          import { useState } from "react";
          export function SwitchWithBreak() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: string, item: string, cond: boolean) => {
              if (kind.length > 0) {
                setIsOpen(true);
                switch (kind) {
                  case "open":
                    if (cond) break;
                    return;
                  default:
                    return;
                }
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/inner-switch-and-loop-break-and-caught-throw.tsx",
        code: `
          import { useState } from "react";
          export function NonExitingBreaksAndCaughtThrow() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const fromSwitchBreak = (kind: string, item: string) => {
              switch (kind) {
                case "a":
                  setIsOpen(true);
                  break;
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + fromSwitchBreak.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/inner-loop-break-still-reaches-following.tsx",
        code: `
          import { useState } from "react";
          export function InnerLoopBreak() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const fromLoopBreak = (items: readonly string[], item: string) => {
              for (const entry of items) {
                if (entry === item) {
                  setIsOpen(true);
                  break;
                }
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + fromLoopBreak.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/caught-throw-still-reaches-following.tsx",
        code: `
          import { useState } from "react";
          declare function log(): void;
          export function CaughtThrow() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const fromCaughtThrow = (flag: boolean, item: string) => {
              try {
                if (flag) {
                  setIsOpen(true);
                  throw new Error("caught");
                }
              } catch {
                log();
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + fromCaughtThrow.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/caught-throw-before-trailing-return.tsx",
        code: `
          import { useState } from "react";
          declare function log(): void;
          export function CaughtThrowBeforeReturn() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const fromCaughtThrow = (flag: boolean, item: string) => {
              try {
                if (flag) {
                  setIsOpen(true);
                  throw new Error("caught");
                }
                return;
              } catch {
                log();
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + fromCaughtThrow.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/try-call-may-throw-before-trailing-return.tsx",
        code: `
          import { useState } from "react";
          declare function risky(): void;
          declare function log(): void;
          export function TryCallBeforeReturn() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const run = (item: string) => {
              try {
                setIsOpen(true);
                risky();
                return;
              } catch {
                log();
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + run.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/try-branch-call-may-throw-before-trailing-return.tsx",
        code: `
          import { useState } from "react";
          declare function risky(): void;
          declare function log(): void;
          export function TryBranchCallBeforeReturn() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const run = (flag: boolean, item: string) => {
              try {
                if (flag) {
                  setIsOpen(true);
                  risky();
                }
                return;
              } catch {
                log();
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + run.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/switch-case-conditional-break-before-return.tsx",
        code: `
          import { useState } from "react";
          export function SwitchCaseBreakBeforeReturn() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: string, cond: boolean, item: string) => {
              switch (kind) {
                case "a":
                  if (cond) {
                    setIsOpen(true);
                    break;
                  }
                  return;
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/switch-case-intervening-break-before-return.tsx",
        code: `
          import { useState } from "react";
          export function SwitchCaseInterveningBreak() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: string, cond: boolean, item: string) => {
              switch (kind) {
                case "a":
                  setIsOpen(true);
                  if (cond) break;
                  return;
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/loop-break-before-trailing-return.tsx",
        code: `
          import { useState } from "react";
          export function LoopBreakBeforeReturn() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (items: readonly string[], item: string) => {
              for (const entry of items) {
                if (entry === item) {
                  setIsOpen(true);
                  break;
                }
                return;
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/loop-nested-block-break-before-return.tsx",
        code: `
          import { useState } from "react";
          export function LoopNestedBlockBreak() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (items: readonly string[], item: string, cond: boolean) => {
              for (const entry of items) {
                if (cond) {
                  setIsOpen(true);
                  {
                    if (entry === item) break;
                    return;
                  }
                }
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/loop-continue-before-trailing-return.tsx",
        code: `
          import { useState } from "react";
          export function LoopContinueBeforeReturn() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (items: readonly string[], item: string) => {
              for (const entry of items) {
                if (entry === item) {
                  setIsOpen(true);
                  continue;
                }
                return;
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/switch-try-return-finally-break.tsx",
        code: `
          import { useState } from "react";
          export function SwitchTryReturnFinallyBreak() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: string, item: string) => {
              switch (kind) {
                case "a":
                  setIsOpen(true);
                  try {
                    return;
                  } finally {
                    break;
                  }
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/switch-write-inside-try-return-finally-break.tsx",
        code: `
          import { useState } from "react";
          export function SwitchWriteInsideTryFinallyBreak() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: string, item: string) => {
              switch (kind) {
                case "a":
                  try {
                    setIsOpen(true);
                    return;
                  } finally {
                    break;
                  }
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/labeled-break-inside-nested-loop-in-switch.tsx",
        code: `
          import { useState } from "react";
          export function LabeledBreakInNestedLoopInSwitch() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: string, items: readonly string[], item: string) => {
              outer: {
                if (kind.length > 0) {
                  setIsOpen(true);
                  switch (kind) {
                    case "a":
                      for (const entry of items) {
                        if (entry === item) break outer;
                      }
                      return;
                    default:
                      return;
                  }
                }
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/try-return-arg-throws.tsx",
        code: `
          import { useState } from "react";
          declare function wrap(a: void, b: string): string;
          declare function risky(item: string): string;
          declare function log(): void;
          export function TryReturnArgThrows() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const run = (item: string) => {
              try {
                return wrap(setIsOpen(true), risky(item));
              } catch {
                log();
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + run.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/outer-try-finally-return-throws.tsx",
        code: `
          import { useState } from "react";
          declare function risky(): string;
          declare function log(): void;
          export function OuterTryFinallyReturnThrows() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const run = (item: string) => {
              try {
                try {
                  setIsOpen(true);
                } finally {
                  return risky();
                }
              } catch {
                log();
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + run.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/outer-try-finally-if-test-throws.tsx",
        code: `
          import { useState } from "react";
          declare function riskyBool(): boolean;
          declare function log(): void;
          export function OuterTryFinallyIfTestThrows() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const runIf = (item: string) => {
              try {
                try {
                  setIsOpen(true);
                } finally {
                  if (riskyBool()) {
                    return;
                  } else {
                    return;
                  }
                }
              } catch {
                log();
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + runIf.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/outer-try-finally-switch-discriminant-throws.tsx",
        code: `
          import { useState } from "react";
          declare function riskyStr(): string;
          declare function log(): void;
          export function OuterTryFinallySwitchDiscriminantThrows() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const runSwitch = (item: string) => {
              try {
                try {
                  setIsOpen(true);
                } finally {
                  switch (riskyStr()) {
                    default:
                      return;
                  }
                }
              } catch {
                log();
              }
              setSelectedItem(item);
            };
            return String(isOpen) + String(selectedItem) + reset.name + runSwitch.name;
          }
        `,
        errors: [{ messageId: "preferReactStateMachine" }],
      },
      {
        filename: "src/switch-case-test-executes.tsx",
        code: `
          import { useState } from "react";
          export function SwitchCaseTestExecutes() {
            const [isOpen, setIsOpen] = useState(false);
            const [selectedItem, setSelectedItem] = useState<string | null>(null);
            const reset = () => {
              setIsOpen(false);
              setSelectedItem(null);
            };
            const onAction = (kind: string, item: string) => {
              switch (kind) {
                case (setIsOpen(true), "a"):
                  break;
                case "b":
                  break;
                case "c":
                  setSelectedItem(item);
                  break;
              }
            };
            return String(isOpen) + String(selectedItem) + reset.name + onAction.name;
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
