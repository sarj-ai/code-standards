import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-canceled-effect-guard.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ERRORS = [{ messageId: "canceledEffectGuard" }];

ruleTester({ lang: "tsx" }).run("no-canceled-effect-guard", rule, {
  valid: [
    {
      name: "O01: cleanup resets guard ref directly or conditionally when unfinished",
      code: `import { useEffect, useRef, useState } from "react";
        declare function fetchHistory(id: string): Promise<string[]>;
        declare function fetchPreview(key: string, signal: AbortSignal): Promise<number>;
        export function ChatDock({ open, sessionId }: { readonly open: boolean; readonly sessionId: string }) {
          const [messages, setMessages] = useState<string[]>([]);
          const started = useRef(false);
          useEffect(() => {
            if (!open || started.current) return;
            started.current = true;
            const cancelled = { current: false };
            void (async () => {
              const history = await fetchHistory(sessionId);
              if (cancelled.current) return;
              setMessages(history);
            })();
            return () => {
              cancelled.current = true;
              started.current = false;
            };
          }, [open, sessionId]);
          return <div>{messages.length}</div>;
        }
        export function Scanner({ queryKey }: { readonly queryKey: string }) {
          const [count, setCount] = useState<number | null>(null);
          const scannedFor = useRef<string | null>(null);
          useEffect(() => {
            if (scannedFor.current === queryKey) return;
            scannedFor.current = queryKey;
            const controller = new AbortController();
            const progress = { answered: false };
            void (async () => {
              const total = await fetchPreview(queryKey, controller.signal);
              if (controller.signal.aborted) return;
              progress.answered = true;
              setCount(total);
            })();
            return () => {
              controller.abort();
              if (!progress.answered) scannedFor.current = null;
            };
          }, [queryKey]);
          return <span>{count ?? "..."}</span>;
        }`,
    },
    {
      name: "O02: write only in completion callback, event listener, or un-aborted timeout",
      code: `import { useEffect, useRef, useState } from "react";
        interface Emitter { on(ev: string, fn: () => void): void; off(ev: string, fn: () => void): void; }
        declare function patchFields(shape: string): Promise<void>;
        export function Reveal({ text }: { readonly text: string }) {
          const [count, setCount] = useState(0);
          const doneRef = useRef(false);
          useEffect(() => {
            if (doneRef.current) return;
            let index = 0;
            const timer = window.setInterval(() => {
              index += 1;
              setCount(index);
              if (index >= text.length) {
                window.clearInterval(timer);
                doneRef.current = true;
              }
            }, 25);
            return () => { window.clearInterval(timer); };
          }, [text]);
          return <p>{text.slice(0, count)}</p>;
        }
        export function Watcher({ room, onEnded }: { readonly room: Emitter; readonly onEnded: () => void }) {
          const ended = useRef(false);
          useEffect(() => {
            const disconnected = () => {
              if (ended.current) return;
              ended.current = true;
              onEnded();
            };
            room.on("disconnected", disconnected);
            return () => { room.off("disconnected", disconnected); };
          }, [room, onEnded]);
          return null;
        }
        export function DebouncedAutosave({ shape }: { readonly shape: string }) {
          const savedShape = useRef("");
          useEffect(() => {
            if (savedShape.current === shape) return;
            const timer = window.setTimeout(() => {
              savedShape.current = shape;
              void patchFields(shape);
            }, 400);
            return () => { window.clearTimeout(timer); };
          }, [shape]);
          return null;
        }`,
    },
    {
      name: "O03: sync write only in early-return branch that registers no cleanup",
      code: `import { useEffect, useRef, useState } from "react";
        declare function sendMessage(text: string): Promise<void>;
        export function AssistantMessage({ text, reducedMotion }: { readonly text: string; readonly reducedMotion: boolean }) {
          const [count, setCount] = useState(0);
          const doneRef = useRef(false);
          useEffect(() => {
            if (doneRef.current) return;
            if (reducedMotion) {
              setCount(text.length);
              doneRef.current = true;
              return;
            }
            let i = 0;
            const timer = window.setInterval(() => {
              i += 1;
              setCount(i);
              if (i >= text.length) {
                window.clearInterval(timer);
                doneRef.current = true;
              }
            }, 30);
            return () => { window.clearInterval(timer); };
          }, [text, reducedMotion]);
          return <p>{text.slice(0, count)}</p>;
        }
        export function PendingFlush({ live, spoke, initialDraft }: { readonly live: boolean; readonly spoke: boolean; readonly initialDraft: string | null }) {
          const pending = useRef<string | null>(initialDraft);
          useEffect(() => {
            if (!live || pending.current === null) return;
            const flush = () => {
              const next = pending.current;
              pending.current = null;
              if (next !== null) void sendMessage(next);
            };
            if (spoke) {
              flush();
              return;
            }
            const timer = window.setTimeout(flush, 600);
            return () => { window.clearTimeout(timer); };
          }, [live, spoke]);
          return null;
        }`,
    },
    {
      name: "O04: opposite polarity enables deferred work instead of skipping it",
      code: `import { useEffect, useRef } from "react";
        export function PinnedFeed({ lines }: { readonly lines: readonly string[] }) {
          const scrollRef = useRef<HTMLDivElement | null>(null);
          const pinned = useRef(true);
          const lineCount = useRef(0);
          useEffect(() => {
            const node = scrollRef.current;
            if (node === null) return;
            if (lines.length > lineCount.current) pinned.current = true;
            lineCount.current = lines.length;
            if (!pinned.current) return;
            const frame = window.requestAnimationFrame(() => {
              node.scrollTop = node.scrollHeight;
            });
            return () => { window.cancelAnimationFrame(frame); };
          }, [lines]);
          return <div ref={scrollRef}>{lines.length}</div>;
        }
        export function LeaveGuard({ blocked }: { readonly blocked: boolean }) {
          const isLeaving = useRef(false);
          useEffect(() => {
            if (!blocked) return;
            isLeaving.current = false;
            const onBeforeUnload = (event: BeforeUnloadEvent) => {
              if (isLeaving.current) return;
              event.preventDefault();
            };
            window.addEventListener("beforeunload", onBeforeUnload);
            return () => {
              isLeaving.current = false;
              window.removeEventListener("beforeunload", onBeforeUnload);
            };
          }, [blocked]);
          return null;
        }`,
    },
    {
      name: "O05: timer handle ref and unrelated sync guard stay silent",
      code: `import { useEffect, useRef, useState } from "react";
        declare function recordImpression(id: string): void;
        export function TimerHandle({ delayMs }: { readonly delayMs: number }) {
          const [ready, setReady] = useState(false);
          const timerRef = useRef<number | null>(null);
          useEffect(() => {
            if (timerRef.current !== null) window.clearTimeout(timerRef.current);
            timerRef.current = window.setTimeout(() => { setReady(true); }, delayMs);
            return () => {
              if (timerRef.current !== null) window.clearTimeout(timerRef.current);
            };
          }, [delayMs]);
          return <span>{String(ready)}</span>;
        }
        export function UnrelatedGuard({ id, intervalMs }: { readonly id: string; readonly intervalMs: number }) {
          const [ticks, setTicks] = useState(0);
          const logged = useRef(false);
          useEffect(() => {
            if (!logged.current) {
              logged.current = true;
              recordImpression(id);
            }
            const timer = window.setInterval(() => { setTicks((n) => n + 1); }, intervalMs);
            return () => { window.clearInterval(timer); };
          }, [id, intervalMs]);
          return <span>{ticks}</span>;
        }`,
    },
    {
      name: "O06: interval poller re-entrancy mutex released in finally stays silent",
      code: `import { useEffect, useRef, useState } from "react";
        declare function fetchEvents(room: string): Promise<string[]>;
        export function LivePoller({ room }: { readonly room: string }) {
          const [events, setEvents] = useState<string[]>([]);
          const busy = useRef(false);
          useEffect(() => {
            const poll = { alive: true };
            const tick = async () => {
              if (busy.current || document.hidden) return;
              busy.current = true;
              try {
                const batch = await fetchEvents(room);
                if (!poll.alive) return;
                setEvents(batch);
              } finally {
                busy.current = false;
              }
            };
            void tick();
            const id = window.setInterval(() => { void tick(); }, 2000);
            return () => {
              poll.alive = false;
              window.clearInterval(id);
            };
          }, [room]);
          return <span>{events.length}</span>;
        }`,
    },
    {
      name: "O07: plain local current object and shadowed non-React useEffect stay silent",
      code: `import { useEffect as useReactEffect, useRef, useState } from "react";
        export function LocalPlainObject() {
          const [shown, setShown] = useState(false);
          useReactEffect(() => {
            const token = { current: false };
            if (token.current) return;
            token.current = true;
            const id = window.setTimeout(() => { setShown(true); }, 300);
            return () => { window.clearTimeout(id); };
          }, []);
          return <div>{String(shown)}</div>;
        }
        export function ShadowedEffect() {
          const started = useRef(false);
          function useEffect(effect: () => (() => void) | void, _deps: readonly unknown[]) {
            return effect();
          }
          const runOnce = () => {
            useEffect(() => {
              if (started.current) return;
              started.current = true;
              const id = window.setTimeout(() => { started.current = true; }, 300);
              return () => { window.clearTimeout(id); };
            }, []);
          };
          return <button onClick={runOnce} type="button">Run</button>;
        }`,
    },
    {
      name: "O08: no cleanup or non-canceling cleanup stays silent",
      code: `import { useEffect, useRef, useState } from "react";
        export function SyncTracker({ screen, onChange }: { readonly screen: string; readonly onChange: (s: string) => void }) {
          const seen = useRef(screen);
          useEffect(() => {
            if (seen.current === screen) return;
            seen.current = screen;
            onChange(screen);
          }, [screen, onChange]);
          return null;
        }
        export function NonCancelingCleanup({ onTeardown }: { readonly onTeardown?: () => void }) {
          const [done, setDone] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            window.setTimeout(() => { setDone(true); }, 350);
            return () => { onTeardown?.(); };
          }, [onTeardown]);
          return <div>{String(done)}</div>;
        }`,
    },
    {
      name: "O09: named cleanup function and local helper resetting guard ref stay silent",
      code: `import { useEffect, useRef, useState } from "react";
        export function NamedCleanup() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const id = window.setTimeout(() => { setReady(true); }, 400);
            const cleanup = () => {
              window.clearTimeout(id);
              started.current = false;
            };
            return cleanup;
          }, []);
          return <div>{String(ready)}</div>;
        }
        export function HelperReset({ target }: { readonly target: number }) {
          const [shown, setShown] = useState(0);
          const targetRef = useRef<number | null>(null);
          useEffect(() => {
            if (targetRef.current === target) return;
            targetRef.current = target;
            let finished = false;
            const release = () => {
              if (!finished) targetRef.current = null;
            };
            const raf = window.requestAnimationFrame(() => {
              finished = true;
              setShown(target);
            });
            return () => {
              window.cancelAnimationFrame(raf);
              release();
            };
          }, [target]);
          return <span>{shown}</span>;
        }`,
    },
    {
      name: "O20: debounced abortable fetch either resets in cleanup or writes after await and abort check",
      code: `import { useEffect, useRef, useState } from "react";
        declare function fetchPreview(key: string, signal: AbortSignal): Promise<number>;
        export function ResetInCleanup({ queryKey }: { readonly queryKey: string }) {
          const [preview, setPreview] = useState<number | null>(null);
          const scannedFor = useRef<string | null>(null);
          useEffect(() => {
            if (scannedFor.current === queryKey) return;
            const controller = new AbortController();
            const progress = { answered: false };
            const ask = async (): Promise<void> => {
              const count = await fetchPreview(queryKey, controller.signal);
              if (controller.signal.aborted) return;
              progress.answered = true;
              setPreview(count);
            };
            const timer = window.setTimeout(() => {
              scannedFor.current = queryKey;
              void ask();
            }, 250);
            return () => {
              controller.abort();
              window.clearTimeout(timer);
              if (!progress.answered) scannedFor.current = null;
            };
          }, [queryKey]);
          return <span>{preview ?? "..."}</span>;
        }
        export function WriteAfterAwait({ queryKey }: { readonly queryKey: string }) {
          const [preview, setPreview] = useState<number | null>(null);
          const scannedFor = useRef<string | null>(null);
          useEffect(() => {
            if (scannedFor.current === queryKey) return;
            const controller = new AbortController();
            const ask = async (): Promise<void> => {
              const count = await fetchPreview(queryKey, controller.signal);
              if (controller.signal.aborted) return;
              scannedFor.current = queryKey;
              setPreview(count);
            };
            const timer = window.setTimeout(() => { void ask(); }, 250);
            return () => {
              controller.abort();
              window.clearTimeout(timer);
            };
          }, [queryKey]);
          return <span>{preview ?? "..."}</span>;
        }`,
    },
    {
      name: "timeout writing guard ref at synchronous completion with cancelled flag stays silent",
      code: `import { useEffect, useRef, useState } from "react";
        export function SafeTimeoutCompletion() {
          const [done, setDone] = useState(false);
          const finishedRef = useRef(false);
          useEffect(() => {
            if (finishedRef.current) return;
            let cancelled = false;
            const timer = window.setTimeout(() => {
              if (cancelled) return;
              setDone(true);
              finishedRef.current = true;
            }, 300);
            return () => {
              cancelled = true;
              window.clearTimeout(timer);
            };
          }, []);
          return <span>{String(done)}</span>;
        }`,
    },
    {
      name: "clearing ref to null when earlier guard requires non-null sibling stays silent",
      code: `import { useEffect, useRef, useState } from "react";
        export function AdoptedSession({ sid }: { readonly sid: string | null }) {
          const [label, setLabel] = useState("idle");
          const adopted = useRef<string | null>(null);
          useEffect(() => {
            if (sid !== null && adopted.current === sid) {
              const settle = window.requestAnimationFrame(() => { setLabel("settled"); });
              return () => { window.cancelAnimationFrame(settle); };
            }
            adopted.current = null;
            if (sid === null) {
              const raf = window.requestAnimationFrame(() => { setLabel("empty"); });
              return () => { window.cancelAnimationFrame(raf); };
            }
            return undefined;
          }, [sid]);
          return <span>{label}</span>;
        }`,
    },
    {
      name: "R2-01: useCallback and useEffectEvent reset helpers called in cleanup stay silent",
      code: `import { useCallback, useEffect, useEffectEvent, useRef, useState } from "react";
        export function CallbackReset({ open }: { readonly open: boolean }) {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          const resetGuard = useCallback(() => { started.current = false; }, []);
          useEffect(() => {
            if (!open || started.current) return;
            started.current = true;
            const id = window.setTimeout(() => { setReady(true); }, 300);
            return () => {
              window.clearTimeout(id);
              resetGuard();
            };
          }, [open, resetGuard]);
          return <div>{String(ready)}</div>;
        }
        export function EffectEventReset({ open }: { readonly open: boolean }) {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          const onReset = useEffectEvent(() => { started.current = false; });
          useEffect(() => {
            if (!open || started.current) return;
            started.current = true;
            const id = window.setTimeout(() => { setReady(true); }, 300);
            return () => {
              window.clearTimeout(id);
              onReset();
            };
          }, [open]);
          return <div>{String(ready)}</div>;
        }`,
    },
    {
      name: "R2-02: unrelated sync guard sharing event emitter object stays silent",
      code: `import { useEffect, useRef, useState } from "react";
        interface RoomBus {
          emit(event: string): void;
          on(event: string, fn: (msg: string) => void): void;
          off(event: string, fn: (msg: string) => void): void;
        }
        export function RoomSubscriber({ room }: { readonly room: RoomBus }) {
          const [last, setLast] = useState("");
          const announced = useRef(false);
          useEffect(() => {
            if (!announced.current) {
              announced.current = true;
              room.emit("joined");
            }
            const onMessage = (msg: string) => setLast(msg);
            room.on("message", onMessage);
            return () => { room.off("message", onMessage); };
          }, [room]);
          return <span>{last}</span>;
        }`,
    },
    {
      name: "R2-03: async write in event handler or fire-and-forget timeout alongside listener stays silent",
      code: `import { useEffect, useRef, useState } from "react";
        declare function trackClick(id: string): Promise<void>;
        declare function saveDraft(shape: string): Promise<void>;
        export function ClickTracker({ id }: { readonly id: string }) {
          const trackedRef = useRef<string | null>(null);
          useEffect(() => {
            if (trackedRef.current === id) return;
            const onClick = async () => {
              trackedRef.current = id;
              await trackClick(id);
            };
            window.addEventListener("click", onClick);
            return () => { window.removeEventListener("click", onClick); };
          }, [id]);
          return null;
        }
        export function DraftAutosaveWithFocus({ shape }: { readonly shape: string }) {
          const [focused, setFocused] = useState(false);
          const savedShape = useRef("");
          useEffect(() => {
            if (savedShape.current === shape) return;
            const onFocus = () => setFocused(true);
            window.addEventListener("focus", onFocus);
            const timer = window.setTimeout(() => {
              savedShape.current = shape;
              void saveDraft(shape).catch(() => {});
            }, 400);
            return () => {
              window.removeEventListener("focus", onFocus);
              window.clearTimeout(timer);
            };
          }, [shape]);
          return <span>{String(focused)}</span>;
        }`,
    },
    {
      name: "R2-04: conjunction guard stays silent when sibling ref is synchronously cleared on path",
      code: `import { useEffect, useRef, useState } from "react";
        export function TwoRefDoneGuard({ target }: { readonly target: string }) {
          const [done, setDone] = useState(false);
          const targetRef = useRef<string | null>(null);
          const completedRef = useRef(false);
          useEffect(() => {
            if (targetRef.current === target && completedRef.current) return;
            targetRef.current = target;
            completedRef.current = false;
            const id = window.setTimeout(() => {
              completedRef.current = true;
              setDone(true);
            }, 500);
            return () => { window.clearTimeout(id); };
          }, [target]);
          return <span>{String(done)}</span>;
        }`,
    },
    {
      name: "R2-05: unconditional synchronous overwrite un-latching ref before timer stays silent",
      code: `import { useEffect, useRef, useState } from "react";
        export function ReversedLatch({ instant, text }: { readonly instant: boolean; readonly text: string }) {
          const [value, setValue] = useState("");
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            if (instant) {
              setValue(text);
              return;
            }
            started.current = false;
            const id = window.setTimeout(() => {
              started.current = true;
              setValue(text);
            }, 300);
            return () => { window.clearTimeout(id); };
          }, [instant, text]);
          return <span>{value}</span>;
        }`,
    },
    {
      name: "Judge-crash: cyclic local ref aliases terminate cleanly without stack overflow",
      code: `import { useEffect, useState } from "react";
        export function CyclicAliases() {
          const [done, setDone] = useState(false);
          const a: { current: boolean } = b;
          const b: { current: boolean } = a;
          useEffect(() => {
            if (a.current) return;
            a.current = true;
            const id = window.setTimeout(() => setDone(true), 300);
            return () => window.clearTimeout(id);
          }, [a]);
          return <span>{String(done)}</span>;
        }`,
    },
    {
      name: "Judge-FP1/FP2: clearing timerRef or aborting controllerRef and setting null before rescheduling stays silent",
      code: `import { useEffect, useRef, useState } from "react";
        export function ResettableTimerRef({ delayMs }: { readonly delayMs: number }) {
          const [ready, setReady] = useState(false);
          const timerRef = useRef<number | null>(null);
          useEffect(() => {
            if (timerRef.current !== null) {
              window.clearTimeout(timerRef.current);
              timerRef.current = null;
            }
            timerRef.current = window.setTimeout(() => { setReady(true); }, delayMs);
            return () => {
              if (timerRef.current !== null) window.clearTimeout(timerRef.current);
            };
          }, [delayMs]);
          return <span>{String(ready)}</span>;
        }
        export function ResettableControllerRef({ url }: { readonly url: string }) {
          const [text, setText] = useState("");
          const controllerRef = useRef<AbortController | null>(null);
          useEffect(() => {
            if (controllerRef.current) {
              controllerRef.current.abort();
              controllerRef.current = null;
            }
            const controller = new AbortController();
            controllerRef.current = controller;
            void fetch(url, { signal: controller.signal }).then((r) => r.text()).then((t) => {
              if (!controller.signal.aborted) setText(t);
            });
            return () => { controllerRef.current?.abort(); };
          }, [url]);
          return <span>{text}</span>;
        }`,
    },
    {
      name: "Judge-FP3/FP4: one-time sync callback sharing listener or observed element stays silent",
      code: `import { useEffect, useRef } from "react";
        export function InitResizeOnce({ onResize }: { readonly onResize: () => void }) {
          const initializedRef = useRef(false);
          useEffect(() => {
            if (!initializedRef.current) {
              initializedRef.current = true;
              onResize();
            }
            window.addEventListener("resize", onResize);
            return () => { window.removeEventListener("resize", onResize); };
          }, [onResize]);
          return null;
        }
        export function MeasureAndObserve({ onMeasure, onResize }: { readonly onMeasure: (h: number) => void; readonly onResize: () => void }) {
          const elRef = useRef<HTMLDivElement | null>(null);
          const measuredRef = useRef(false);
          useEffect(() => {
            const el = elRef.current;
            if (el === null) return;
            if (!measuredRef.current) {
              measuredRef.current = true;
              onMeasure(el.getBoundingClientRect().height);
            }
            const observer = new ResizeObserver(onResize);
            observer.observe(el);
            return () => { observer.unobserve(el); };
          }, [onMeasure, onResize]);
          return <div ref={elRef} />;
        }`,
    },
    {
      name: "Judge-FP5: cleanup calling parameter-passing local reset helper stays silent",
      code: `import { type MutableRefObject, useEffect, useRef, useState } from "react";
        function resetFlag(flagRef: MutableRefObject<boolean>): void {
          flagRef.current = false;
        }
        export function ParamResetHelper() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            let done = false;
            const id = window.setTimeout(() => {
              done = true;
              setReady(true);
            }, 300);
            return () => {
              window.clearTimeout(id);
              if (!done) resetFlag(started);
            };
          }, []);
          return <span>{String(ready)}</span>;
        }`,
    },
    {
      name: "Judge-FP6: AbortSignal abort listener or onabort resetting ref stays silent",
      code: `import { useEffect, useRef, useState } from "react";
        declare function loadItems(signal: AbortSignal): Promise<string[]>;
        export function AbortListenerReset() {
          const [items, setItems] = useState<string[]>([]);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const controller = new AbortController();
            let settled = false;
            controller.signal.addEventListener("abort", () => {
              if (!settled) started.current = false;
            });
            void loadItems(controller.signal).then((data) => {
              if (controller.signal.aborted) return;
              settled = true;
              setItems(data);
            });
            return () => { controller.abort(); };
          }, []);
          return <span>{items.length}</span>;
        }
        export function OnAbortHandlerReset() {
          const [items, setItems] = useState<string[]>([]);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const controller = new AbortController();
            let settled = false;
            controller.signal.onabort = () => {
              if (!settled) started.current = false;
            };
            void loadItems(controller.signal).then((data) => {
              if (controller.signal.aborted) return;
              settled = true;
              setItems(data);
            });
            return () => { controller.abort(); };
          }, []);
          return <span>{items.length}</span>;
        }`,
    },
    {
      name: "spread args in useEffect and non-computed property key matching ref name stay silent",
      code: `import { useEffect, useRef, useState } from "react";
        export function SpreadEffectAndPropKey({ args }: { readonly args: readonly [() => void, readonly unknown[]] }) {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(...args);
          useEffect(() => {
            const opts = { started: true };
            if (opts.started) {
              const id = window.setTimeout(() => setReady(true), 300);
              return () => window.clearTimeout(id);
            }
            return undefined;
          }, []);
          return <span>{String(ready)}:{String(started.current)}</span>;
        }`,
    },
    {
      name: "test files are excluded",
      filename: "src/delayed-welcome.test.tsx",
      code: `import { useEffect, useRef, useState } from "react";
        export function DelayedWelcome() {
          const [shown, setShown] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const timer = window.setTimeout(() => { setShown(true); }, 300);
            return () => { window.clearTimeout(timer); };
          }, []);
          return <div>{String(shown)}</div>;
        }`,
    },
    {
      name: "story files are excluded",
      filename: "src/delayed-welcome.stories.tsx",
      code: `import { useEffect, useRef, useState } from "react";
        export function DelayedWelcome() {
          const [shown, setShown] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const timer = window.setTimeout(() => { setShown(true); }, 300);
            return () => { window.clearTimeout(timer); };
          }, []);
          return <div>{String(shown)}</div>;
        }`,
    },
  ],
  invalid: [
    {
      name: "O10: boolean latch with setTimeout and async polling loop canceled without reset",
      code: `import { useEffect, useRef, useState } from "react";
        declare function fetchTail(): Promise<number>;
        declare function fetchEvents(cursor: number): Promise<string[]>;
        export function AutoStart({ autoStart, begin }: { readonly autoStart: boolean; readonly begin: () => void }) {
          const autoStarted = useRef(false);
          useEffect(() => {
            if (!autoStart || autoStarted.current) return;
            autoStarted.current = true;
            const timer = setTimeout(begin, 0);
            return () => { clearTimeout(timer); };
          }, [autoStart, begin]);
          return null;
        }
        export function EventPoller() {
          const [events, setEvents] = useState<string[]>([]);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            let cancelled = false;
            let timer: ReturnType<typeof setTimeout> | undefined;
            const tick = async (cursor: number) => {
              const next = await fetchEvents(cursor);
              if (!cancelled) setEvents(next);
              if (!cancelled) {
                timer = setTimeout(() => { void tick(cursor + next.length); }, 1200);
              }
            };
            const start = async () => {
              const tail = await fetchTail();
              if (!cancelled) void tick(tail);
            };
            void start();
            return () => {
              cancelled = true;
              if (timer) clearTimeout(timer);
            };
          }, []);
          return <span>{events.length}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "O11: value-equality guard with interval and multiple timers canceled without reset",
      code: `import { useEffect, useRef, useState } from "react";
        export function Typewriter({ target }: { readonly target: string | undefined }) {
          const [value, setValue] = useState("");
          const targetRef = useRef<string | undefined>(undefined);
          useEffect(() => {
            if (!target || target === targetRef.current) return undefined;
            targetRef.current = target;
            let i = 0;
            const id = window.setInterval(() => {
              i += 1;
              setValue(target.slice(0, i));
              if (i >= target.length) window.clearInterval(id);
            }, 28);
            return () => { window.clearInterval(id); };
          }, [target]);
          return <span>{value}</span>;
        }
        export function DateCue({ typing, onDone }: { readonly typing: string | undefined; readonly onDone: () => void }) {
          const [open, setOpen] = useState(false);
          const typingRef = useRef<string | undefined>(undefined);
          useEffect(() => {
            if (typing === undefined || typing === typingRef.current) {
              if (typing === undefined) typingRef.current = undefined;
              return;
            }
            typingRef.current = typing;
            setOpen(true);
            const t1 = setTimeout(() => { setOpen(false); }, 400);
            const t2 = setTimeout(onDone, 1200);
            return () => {
              clearTimeout(t1);
              clearTimeout(t2);
            };
          }, [typing, onDone]);
          return <div>{String(open)}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "O12: pre-write local alias guard including write-before-compare",
      code: `import { useEffect, useRef, useState } from "react";
        export function LiveNumber({ value }: { readonly value: number }) {
          const [shown, setShown] = useState(value);
          const from = useRef(value);
          useEffect(() => {
            const start = from.current;
            if (start === value) return;
            from.current = value;
            let frame = window.requestAnimationFrame(() => { setShown(value); });
            return () => { window.cancelAnimationFrame(frame); };
          }, [value]);
          return <span>{shown}</span>;
        }
        export function StepHop({ step }: { readonly step: number }) {
          const nodeRef = useRef<HTMLSpanElement | null>(null);
          const shownStep = useRef(step);
          useEffect(() => {
            const previous = shownStep.current;
            shownStep.current = step;
            const node = nodeRef.current;
            if (step <= previous || node === null) return;
            const anim = node.animate([{ opacity: 0.5 }, { opacity: 1 }], { duration: 320 });
            return () => { anim.cancel(); };
          }, [step]);
          return <span ref={nodeRef}>{step}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "O13: guarded if-block with top-level cancel flag and transition guard returning cleanup inside branch",
      code: `import { useEffect, useRef, useState } from "react";
        declare function readDocument(id: number): Promise<string>;
        declare function downloadLog(): void;
        export function DocumentReader({ jobId }: { readonly jobId: number | null }) {
          const [content, setContent] = useState<string | null>(null);
          const startedRef = useRef(0);
          const aliveRef = useRef(true);
          useEffect(() => {
            aliveRef.current = true;
            if (jobId !== null && startedRef.current !== jobId) {
              startedRef.current = jobId;
              const run = async () => {
                const text = await readDocument(jobId);
                if (!aliveRef.current || startedRef.current !== jobId) return;
                setContent(text);
              };
              void run();
            }
            return () => { aliveRef.current = false; };
          }, [jobId]);
          return <div>{content}</div>;
        }
        export function TranscriptDownloader({ state }: { readonly state: "connected" | "disconnected" }) {
          const prevStateRef = useRef(state);
          useEffect(() => {
            const prevState = prevStateRef.current;
            const currentState = state;
            prevStateRef.current = currentState;
            if (prevState !== "disconnected" && currentState === "disconnected") {
              const timeoutId = setTimeout(() => { downloadLog(); }, 500);
              return () => { clearTimeout(timeoutId); };
            }
            return undefined;
          }, [state]);
          return null;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "O14: negated latch and null-clear without restoring ref in cleanup",
      code: `import { useEffect, useRef, useState } from "react";
        export function CallEnded({ id, status }: { readonly id: string | null; readonly status: "ended" | "live" }) {
          const [shown, setShown] = useState(false);
          const live = useRef<string | null>(null);
          useEffect(() => {
            if (status === "live") {
              live.current = id;
              return;
            }
            if (status !== "ended" || id === null || live.current !== id) return;
            live.current = null;
            setShown(true);
            const timer = setTimeout(() => { setShown(false); }, 4000);
            return () => { clearTimeout(timer); };
          }, [id, status]);
          return <div>{String(shown)}</div>;
        }
        export function PendingTrigger({ onReady }: { readonly onReady: () => void }) {
          const pending = useRef(true);
          useEffect(() => {
            if (!pending.current) return;
            pending.current = false;
            const timer = setTimeout(onReady, 300);
            return () => { clearTimeout(timer); };
          }, [onReady]);
          return null;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "O15: RAF, AbortController, Web Animation, and event listener cancellations",
      code: `import { useEffect, useRef, useState } from "react";
        declare function loadProfile(id: string, signal: AbortSignal): Promise<string>;
        export function Counter({ target }: { readonly target: number }) {
          const [value, setValue] = useState(0);
          const animatedRef = useRef<number | null>(null);
          useEffect(() => {
            if (animatedRef.current === target) return;
            animatedRef.current = target;
            const raf = requestAnimationFrame(() => { setValue(target); });
            return () => { cancelAnimationFrame(raf); };
          }, [target]);
          return <span>{value}</span>;
        }
        export function ProfileLoader({ userId }: { readonly userId: string }) {
          const [name, setName] = useState("");
          const loadedFor = useRef<string | null>(null);
          useEffect(() => {
            if (loadedFor.current === userId) return;
            loadedFor.current = userId;
            const controller = new AbortController();
            void loadProfile(userId, controller.signal).then((res) => {
              if (!controller.signal.aborted) setName(res);
            });
            return () => { controller.abort(); };
          }, [userId]);
          return <span>{name}</span>;
        }
        export function Pulse({ trigger }: { readonly trigger: number }) {
          const elRef = useRef<HTMLDivElement | null>(null);
          const lastTrigger = useRef(0);
          useEffect(() => {
            const el = elRef.current;
            if (el === null || lastTrigger.current === trigger) return;
            lastTrigger.current = trigger;
            const anim = el.animate([{ opacity: 0.4 }, { opacity: 1 }], { duration: 400 });
            return () => { anim.cancel(); };
          }, [trigger]);
          return <div ref={elRef}>{trigger}</div>;
        }
        export function ResizeSub({ onResize }: { readonly onResize: () => void }) {
          const subscribed = useRef(false);
          useEffect(() => {
            if (subscribed.current) return;
            subscribed.current = true;
            window.addEventListener("resize", onResize);
            return () => { window.removeEventListener("resize", onResize); };
          }, [onResize]);
          return null;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "O16: useLayoutEffect, React.useEffect, and aliased useEffect import",
      code: `import * as React from "react";
        import { useEffect as useMountEffect, useLayoutEffect, useRef, useState } from "react";
        export function LayoutMeasure() {
          const [width, setWidth] = useState(0);
          const measured = useRef(false);
          useLayoutEffect(() => {
            if (measured.current) return;
            measured.current = true;
            const raf = window.requestAnimationFrame(() => { setWidth(window.innerWidth); });
            return () => { window.cancelAnimationFrame(raf); };
          }, []);
          return <span>{width}</span>;
        }
        export function NamespaceBoot() {
          const [ready, setReady] = React.useState(false);
          const booted = React.useRef(false);
          React.useEffect(() => {
            if (booted.current) return;
            booted.current = true;
            const id = window.setTimeout(() => { setReady(true); }, 200);
            return () => { window.clearTimeout(id); };
          }, []);
          return <span>{String(ready)}</span>;
        }
        export function AliasedBoot() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useMountEffect(() => {
            if (started.current) return;
            started.current = true;
            const id = window.setTimeout(() => { setReady(true); }, 200);
            return () => { window.clearTimeout(id); };
          }, []);
          return <span>{String(ready)}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "O17: fake reset writing same skipping value or resetting a different ref",
      code: `import { useEffect, useRef, useState } from "react";
        export function SameValueReset() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const id = window.setTimeout(() => { setReady(true); }, 300);
            return () => {
              window.clearTimeout(id);
              started.current = true;
            };
          }, []);
          return <span>{String(ready)}</span>;
        }
        export function WrongRefReset() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          const otherRef = useRef(true);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const id = window.setTimeout(() => { setReady(true); }, 300);
            return () => {
              window.clearTimeout(id);
              otherRef.current = false;
            };
          }, []);
          return <span>{String(ready)}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "O18: indirect named cleanup and helper-mediated cancel flag mutation",
      code: `import { useEffect, useRef, useState } from "react";
        declare function fetchSummary(key: string): Promise<string>;
        export function NamedCleanup({ keyId }: { readonly keyId: string }) {
          const [summary, setSummary] = useState("");
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const cancelled = { current: false };
            const timer = window.setTimeout(() => {
              void fetchSummary(keyId).then((res) => {
                if (!cancelled.current) setSummary(res);
              });
            }, 200);
            const stop = () => {
              cancelled.current = true;
              window.clearTimeout(timer);
            };
            return stop;
          }, [keyId]);
          return <span>{summary}</span>;
        }
        export function HelperCancelFlag({ keyId }: { readonly keyId: string }) {
          const [summary, setSummary] = useState("");
          const loadedKey = useRef<string | null>(null);
          useEffect(() => {
            if (loadedKey.current === keyId) return;
            loadedKey.current = keyId;
            const token = { aborted: false };
            const cancel = () => { token.aborted = true; };
            void fetchSummary(keyId).then((res) => {
              if (!token.aborted) setSummary(res);
            });
            return () => { cancel(); };
          }, [keyId]);
          return <span>{summary}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "O19: multi-guard effect where only one ref is reset in cleanup",
      code: `import { useEffect, useRef, useState } from "react";
        declare function verifyCode(code: string): Promise<{ ok: boolean }>;
        export function AutoVerify({ code }: { readonly code: string }) {
          const [status, setStatus] = useState("idle");
          const submittedRef = useRef("");
          const inFlightRef = useRef(false);
          useEffect(() => {
            if (code.length !== 4) return;
            if (inFlightRef.current || submittedRef.current === code) return;
            submittedRef.current = code;
            inFlightRef.current = true;
            let cancelled = false;
            verifyCode(code)
              .then((res) => {
                if (cancelled) return;
                setStatus(res.ok ? "ok" : "wrong");
              })
              .finally(() => {
                inFlightRef.current = false;
              });
            return () => {
              cancelled = true;
              inFlightRef.current = false;
            };
          }, [code]);
          return <span>{status}</span>;
        }`,
      errors: ERRORS,
    },
    {
      name: "O20: ref written inside setTimeout before abortable fetch without cleanup reset",
      code: `import { useEffect, useRef, useState } from "react";
        declare function fetchPreview(key: string, signal: AbortSignal): Promise<number>;
        export function DebouncedPreview({ queryKey }: { readonly queryKey: string }) {
          const [preview, setPreview] = useState<number | null>(null);
          const scannedFor = useRef<string | null>(null);
          useEffect(() => {
            if (scannedFor.current === queryKey) return;
            const controller = new AbortController();
            const ask = async (): Promise<void> => {
              const count = await fetchPreview(queryKey, controller.signal);
              if (controller.signal.aborted) return;
              setPreview(count);
            };
            const timer = window.setTimeout(() => {
              scannedFor.current = queryKey;
              void ask();
            }, 250);
            return () => {
              controller.abort();
              window.clearTimeout(timer);
            };
          }, [queryKey]);
          return <span>{preview ?? "..."}</span>;
        }`,
      errors: ERRORS,
    },
    {
      name: "R2-06: compound logical/arithmetic assignments and update expressions on guard ref",
      code: `import { useEffect, useRef, useState } from "react";
        export function CompoundOrLatch() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current ||= true;
            const id = window.setTimeout(() => setReady(true), 300);
            return () => window.clearTimeout(id);
          }, []);
          return <span>{String(ready)}</span>;
        }
        export function CompoundNullishLatch({ target }: { readonly target: string }) {
          const [shown, setShown] = useState("");
          const targetRef = useRef<string | null>(null);
          useEffect(() => {
            if (targetRef.current === target) return;
            targetRef.current ??= target;
            const id = window.setTimeout(() => setShown(target), 300);
            return () => window.clearTimeout(id);
          }, [target]);
          return <span>{shown}</span>;
        }
        export function CounterCompoundLatch() {
          const [ready, setReady] = useState(false);
          const runs = useRef(0);
          useEffect(() => {
            if (runs.current > 0) return;
            runs.current += 1;
            const id = window.setTimeout(() => setReady(true), 300);
            return () => window.clearTimeout(id);
          }, []);
          return <span>{String(ready)}</span>;
        }
        export function CounterUpdateExprLatch() {
          const [ready, setReady] = useState(false);
          const runs = useRef(0);
          useEffect(() => {
            if (runs.current > 0) return;
            runs.current++;
            const id = window.setTimeout(() => setReady(true), 300);
            return () => window.clearTimeout(id);
          }, []);
          return <span>{String(ready)}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "R2-07: local const RHS aliases and fake cleanup reset via local const",
      code: `import { useEffect, useRef, useState } from "react";
        export function LocalConstRhs() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            const flag = true;
            started.current = flag;
            const id = window.setTimeout(() => setReady(true), 300);
            return () => window.clearTimeout(id);
          }, []);
          return <span>{String(ready)}</span>;
        }
        export function LocalControllerRhs() {
          const [data, setData] = useState("");
          const controllerRef = useRef<AbortController | null>(null);
          useEffect(() => {
            if (controllerRef.current) return;
            const controller = new AbortController();
            controllerRef.current = controller;
            void fetch("/api/data", { signal: controller.signal }).then((r) => r.text()).then((t) => {
              if (!controller.signal.aborted) setData(t);
            });
            return () => { controller.abort(); };
          }, []);
          return <span>{data}</span>;
        }
        export function FakeCleanupLocalConst() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const id = window.setTimeout(() => setReady(true), 300);
            return () => {
              window.clearTimeout(id);
              const latched = true;
              started.current = latched;
            };
          }, []);
          return <span>{String(ready)}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "R2-08: non-nullish typed prop, template literal, String(), and Date.now() written after null guard",
      code: `import { useEffect, useRef, useState } from "react";
        export function TypedPropGuard({ itemId }: { readonly itemId: string }) {
          const [done, setDone] = useState(false);
          const activeId = useRef<string | null>(null);
          useEffect(() => {
            if (activeId.current !== null) return;
            activeId.current = itemId;
            const id = window.setTimeout(() => setDone(true), 300);
            return () => window.clearTimeout(id);
          }, [itemId]);
          return <span>{String(done)}</span>;
        }
        export function TemplateLiteralGuard({ id }: { readonly id: string }) {
          const [done, setDone] = useState(false);
          const activeKey = useRef<string | null>(null);
          useEffect(() => {
            if (activeKey.current !== null) return;
            activeKey.current = \`item-\${id}\`;
            const timer = window.setTimeout(() => setDone(true), 300);
            return () => window.clearTimeout(timer);
          }, [id]);
          return <span>{String(done)}</span>;
        }
        export function NowGuard() {
          const [done, setDone] = useState(false);
          const stamp = useRef<number | null>(null);
          useEffect(() => {
            if (stamp.current !== null) return;
            stamp.current = Date.now();
            const timer = window.setTimeout(() => setDone(true), 300);
            return () => window.clearTimeout(timer);
          }, []);
          return <span>{String(done)}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "R2-09: destructured RefObject prop via inline type and same-file interface",
      code: `import { type RefObject, useEffect, useState } from "react";
        interface BootProps { readonly startedRef: RefObject<boolean>; }
        export function InlineRefProp({ startedRef }: { readonly startedRef: RefObject<boolean> }) {
          const [ready, setReady] = useState(false);
          useEffect(() => {
            if (startedRef.current) return;
            startedRef.current = true;
            const id = window.setTimeout(() => setReady(true), 300);
            return () => window.clearTimeout(id);
          }, [startedRef]);
          return <span>{String(ready)}</span>;
        }
        export function InterfaceRefProp({ startedRef }: BootProps) {
          const [ready, setReady] = useState(false);
          useEffect(() => {
            if (startedRef.current) return;
            startedRef.current = true;
            const id = window.setTimeout(() => setReady(true), 300);
            return () => window.clearTimeout(id);
          }, [startedRef]);
          return <span>{String(ready)}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "R2-10: guard inside switch case consequent without block wrapper",
      code: `import { useEffect, useRef, useState } from "react";
        export function SwitchCaseGuard({ status }: { readonly status: "idle" | "ready" }) {
          const [done, setDone] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            switch (status) {
              case "ready":
                if (started.current) return;
                started.current = true;
                const id = window.setTimeout(() => setDone(true), 300);
                return () => window.clearTimeout(id);
              default:
                return;
            }
          }, [status]);
          return <span>{String(done)}</span>;
        }`,
      errors: ERRORS,
    },
    {
      name: "R2-11: synchronous helper writing guard ref and useCallback cleanup",
      code: `import { useCallback, useEffect, useRef, useState } from "react";
        export function SyncHelperWrite() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            const claim = () => { started.current = true; };
            claim();
            const id = window.setTimeout(() => setReady(true), 300);
            return () => window.clearTimeout(id);
          }, []);
          return <span>{String(ready)}</span>;
        }
        export function UseCallbackCleanup() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          const timerRef = useRef<number | null>(null);
          const stop = useCallback(() => {
            if (timerRef.current !== null) window.clearTimeout(timerRef.current);
          }, []);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            timerRef.current = window.setTimeout(() => setReady(true), 300);
            return stop;
          }, [stop]);
          return <span>{String(ready)}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "R2-12: dead cleanup branch and inverted completion-flag reset still report",
      code: `import { useEffect, useRef, useState } from "react";
        export function DeadBranchReset() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const id = window.setTimeout(() => setReady(true), 300);
            return () => {
              window.clearTimeout(id);
              if (false) started.current = false;
            };
          }, []);
          return <span>{String(ready)}</span>;
        }
        export function InvertedDoneCleanup() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            let done = false;
            const id = window.setTimeout(() => {
              done = true;
              setReady(true);
            }, 300);
            return () => {
              window.clearTimeout(id);
              if (done) started.current = false;
            };
          }, []);
          return <span>{String(ready)}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "mutation killers: React.RefObject qualified prop, loose equality, negated disjunction block, and spread clearTimeout",
      code: `import * as React from "react";
        import { useEffect, useRef, useState } from "react";
        export function QualifiedRefProp({ startedRef }: { readonly startedRef: React.RefObject<boolean> }) {
          const [ready, setReady] = useState(false);
          useEffect(() => {
            if (startedRef.current) return;
            startedRef.current = true;
            const id = window.setTimeout(() => setReady(true), 300);
            return () => window.clearTimeout(id);
          }, [startedRef]);
          return <span>{String(ready)}</span>;
        }
        export function LooseEqualityGuard({ target }: { readonly target: string }) {
          const [shown, setShown] = useState("");
          const targetRef = useRef<string | null>(null);
          useEffect(() => {
            if (targetRef.current == target) return;
            targetRef.current = target;
            const id = window.setTimeout(() => setShown(target), 300);
            return () => window.clearTimeout(id);
          }, [target]);
          return <span>{shown}</span>;
        }
        export function NegatedDisjunctionElseBlock({ id }: { readonly id: string | null }) {
          const [shown, setShown] = useState("");
          const liveRef = useRef<string | null>(null);
          useEffect(() => {
            let timer: number | undefined;
            if (id === null || liveRef.current != id) {
              // noop
            } else {
              liveRef.current = null;
              timer = window.setTimeout(() => setShown(id), 300);
            }
            return () => {
              if (timer !== undefined) window.clearTimeout(timer);
            };
          }, [id]);
          return <span>{shown}</span>;
        }
        export function SpreadClearTimeout() {
          const [ready, setReady] = useState(false);
          const started = useRef(false);
          useEffect(() => {
            if (started.current) return;
            started.current = true;
            const ids: [number] = [window.setTimeout(() => setReady(true), 300)];
            return () => { window.clearTimeout(...ids); };
          }, []);
          return <span>{String(ready)}</span>;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS, ...ERRORS],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-canceled-effect-guard"])).resolves.toBe(2);
});
