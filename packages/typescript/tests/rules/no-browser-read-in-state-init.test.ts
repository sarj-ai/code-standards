import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-browser-read-in-state-init.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ERRORS = [{ messageId: "browserReadInStateInit" }];

ruleTester({ lang: "tsx" }).run("no-browser-read-in-state-init", rule, {
  valid: [
    {
      name: "N01: client-only SPA module without use client directive stays silent",
      code: `import { useState } from "react";
        export function ThemePicker() {
          const [theme] = useState(() => localStorage.getItem("theme") ?? "system");
          return <span>{theme}</span>;
        }`,
    },
    {
      name: "N02: shadowed props and non-computed member properties stay silent",
      code: `"use client";
        import { useState } from "react";
        export function TransferPanel({ history, location, prefill, screen }: {
          readonly history: readonly string[];
          readonly location: { readonly city: string };
          readonly prefill?: { readonly window?: string };
          readonly screen: { readonly kind: string };
        }) {
          const [kind] = useState(screen.kind === "between" ? "between" : "toCurrent");
          const [visit] = useState<string>(prefill?.window ?? "");
          const [entries] = useState(() => history.slice(0, 5));
          const [city] = useState(() => location.city);
          return <div>{kind}:{visit}:{entries.length}:{city}</div>;
        }`,
    },
    {
      name: "N03: type annotations, string literals, and comments mentioning browser globals stay silent",
      code: `"use client";
        import { useState } from "react";
        type Screen = "call" | "home";
        export function StoragePreview() {
          // Mentions window.localStorage.getItem and document.cookie
          const [popup] = useState<Window | null>(null);
          const [winRef] = useState<typeof window | null>(null);
          const [screen] = useState<Screen>("home");
          const [hint] = useState("localStorage.getItem('k') || document.cookie");
          return <pre>{screen}:{hint}:{String(Boolean(popup))}:{String(Boolean(winRef))}</pre>;
        }`,
    },
    {
      name: "N04: double-arrow callback stored in state stays silent",
      code: `"use client";
        import { useState } from "react";
        export function StoredReader() {
          const [readSaved] = useState<() => string | null>(() => () => localStorage.getItem("saved-token"));
          return <button onClick={() => { readSaved(); }} type="button">Load</button>;
        }`,
    },
    {
      name: "N05: helper returning closure with localStorage and shadowed param stays silent",
      code: `"use client";
        import { useState } from "react";
        const store = { read(key: string) { return window.localStorage.getItem(key); } };
        function readState(sp: URLSearchParams, fallback: string) {
          const isDay = (store: string | null) => Boolean(store && /^\\d{4}-\\d{2}-\\d{2}$/.test(store));
          const raw = sp.get("day");
          return {
            day: isDay(raw) ? raw : fallback,
            persist(next: string) { window.localStorage.setItem("day", next); },
          };
        }
        export function DraftBox({ fallback, search }: { readonly fallback: string; readonly search: string }) {
          const [initial] = useState(() => readState(new URLSearchParams(search), fallback));
          return <button onClick={() => initial.persist(initial.day)} type="button">{initial.day}</button>;
        }`,
    },
    {
      name: "N06: isomorphic globalThis APIs stay silent",
      code: `"use client";
        import { useState } from "react";
        export function LocaleSeed({ seed, seedUrl }: { readonly seed: { readonly items: string[] }; readonly seedUrl: string }) {
          const [copy] = useState(() => globalThis.structuredClone(seed));
          const [host] = useState(() => new globalThis.URL(seedUrl).host);
          const [id] = useState(() => globalThis.crypto.randomUUID());
          const [started] = useState(() => performance.now());
          return <div>{copy.items.length}:{host}:{id}:{started}</div>;
        }`,
    },
    {
      name: "N07: shadowed non-React useState and useSyncExternalStore stay silent",
      code: `"use client";
        import { useSyncExternalStore } from "react";
        function subscribeResize(onChange: () => void): () => void {
          window.addEventListener("resize", onChange);
          return () => window.removeEventListener("resize", onChange);
        }
        function useState<T>(factory: () => T): readonly [T] {
          return [factory()];
        }
        export function MobileBadge() {
          const mobile = useSyncExternalStore(subscribeResize, () => window.innerWidth < 768, () => false);
          const [label] = useState(() => (mobile ? "mobile" : "desktop"));
          return <span>{label}</span>;
        }`,
    },
    {
      name: "N07b: non-React imported useState stays silent",
      code: `"use client";
        import { useState } from "./local-state";
        export function CustomHook() {
          const [x] = useState(() => localStorage.getItem("k"));
          return <span>{x}</span>;
        }`,
    },
    {
      name: "N08: unexported local child behind useSyncExternalStore early-return guard stays silent",
      code: `"use client";
        import { useState, useSyncExternalStore } from "react";
        const subscribeNever = () => () => {};
        function FirstHint() {
          const [show] = useState(() => window.sessionStorage.getItem("hint") === null);
          return show ? <aside>Hint</aside> : null;
        }
        export function JourneyPage() {
          const onClient = useSyncExternalStore(subscribeNever, () => true, () => false);
          if (!onClient) return <div />;
          return <main><FirstHint /></main>;
        }`,
    },
    {
      name: "N08b: unexported local child behind mounted ternary and named server snapshot stays silent",
      code: `"use client";
        import { useState, useSyncExternalStore } from "react";
        const subscribeNever = () => () => {};
        function onClient() { return true; }
        function onServer() { return false; }
        function LiveBoard() {
          const [prefs] = useState(() => localStorage.getItem("prefs") ?? "");
          return <div>{prefs}</div>;
        }
        export function LiveView() {
          const mounted = useSyncExternalStore(subscribeNever, onClient, onServer);
          return mounted ? <LiveBoard /> : <div />;
        }`,
    },
    {
      name: "N08c: unexported local child behind useEffect mounted state stays silent",
      code: `"use client";
        import { useEffect, useState } from "react";
        function LiveBoard() {
          const [prefs] = useState(() => localStorage.getItem("prefs") ?? "");
          return <div>{prefs}</div>;
        }
        export function LiveView() {
          const [mounted, setMounted] = useState(false);
          useEffect(() => { setMounted(true); }, []);
          return <section>{mounted && <LiveBoard />}</section>;
        }`,
    },
    {
      name: "N08d: transitively gated unexported grandchild stays silent",
      code: `"use client";
        import { useState, useSyncExternalStore } from "react";
        const subscribeNever = () => () => {};
        function FirstHint() {
          const [show] = useState(() => window.sessionStorage.getItem("hint") === null);
          return show ? <aside>Hint</aside> : null;
        }
        function JourneyPlayer() {
          return <main><FirstHint /></main>;
        }
        export function JourneyPage() {
          const onClient = useSyncExternalStore(subscribeNever, () => true, () => false);
          if (!onClient) return <div />;
          return <JourneyPlayer />;
        }`,
    },
    {
      name: "R2-F04: local useMounted hook wrapping useState(false) and useEffect stays silent",
      code: `"use client";
        import { useEffect, useState } from "react";
        function useMounted() {
          const [mounted, setMounted] = useState(false);
          useEffect(() => { setMounted(true); }, []);
          return mounted;
        }
        function ClientOnlyChild() {
          const [theme] = useState(() => localStorage.getItem("theme") ?? "light");
          return <div>{theme}</div>;
        }
        export function Page() {
          const mounted = useMounted();
          if (!mounted) return null;
          return <ClientOnlyChild />;
        }`,
    },
    {
      name: "R2-F08: const alias of mounted flag keeps unexported child silent",
      code: `"use client";
        import { useState, useSyncExternalStore } from "react";
        const subscribeNever = () => () => {};
        function ClientChild() {
          const [v] = useState(() => localStorage.getItem("k") ?? "");
          return <div>{v}</div>;
        }
        export function Page() {
          const onClient = useSyncExternalStore(subscribeNever, () => true, () => false);
          const ready = onClient;
          if (!ready) return null;
          return <ClientChild />;
        }`,
    },
    {
      name: "R2-F09: non-array lazy stream .map callback stays silent",
      code: `"use client";
        import { useState } from "react";
        interface LazyStream<T> { map<U>(fn: (x: T) => U): LazyStream<U>; }
        export function Comp({ stream }: { readonly stream: LazyStream<number> }) {
          const [derived] = useState(() => stream.map((x) => x + window.innerWidth));
          return <div>{String(Boolean(derived))}</div>;
        }`,
    },
    {
      name: "R2-F15: click-gated modal behind useState(false) stays silent",
      code: `"use client";
        import { useState } from "react";
        function ModalBody() {
          const [v] = useState(() => localStorage.getItem("draft") ?? "");
          return <div>{v}</div>;
        }
        export function Page() {
          const [open, setOpen] = useState(false);
          return (
            <div>
              <button onClick={() => setOpen(true)} type="button">Open</button>
              {open ? <ModalBody /> : null}
            </div>
          );
        }`,
    },
    {
      name: "R2-FA08: pure property on local object with sibling browser property stays silent",
      code: `"use client";
        import { useState } from "react";
        export function Comp() {
          const env = {
            fallback: "light",
            current: typeof window !== "undefined" ? window.location.pathname : "/",
          };
          const [theme] = useState(env.fallback);
          return <div>{theme}</div>;
        }`,
    },
    {
      name: "R2-FA11: nested render helper defined after mounted guard stays silent",
      code: `"use client";
        import { useEffect, useState } from "react";
        function ClientChild() {
          const [v] = useState(() => localStorage.getItem("k") ?? "");
          return <div>{v}</div>;
        }
        export function Page() {
          const [mounted, setMounted] = useState(false);
          useEffect(() => { setMounted(true); }, []);
          if (!mounted) return null;
          const renderInner = () => <ClientChild />;
          return <main>{renderInner()}</main>;
        }`,
    },
    {
      name: "Judge-1: destructured pure property from local config identifier with sibling browser check stays silent",
      code: `"use client";
        import { useState } from "react";
        const ENV = { defaultLocale: "en", isBrowser: typeof window !== "undefined" };
        export function LocaleBadge() {
          const { defaultLocale } = ENV;
          const [locale] = useState(defaultLocale);
          return <span>{locale}</span>;
        }`,
    },
    {
      name: "mounted guards with === true, !== true, === false, !== false, != false, || and && operators stay silent",
      code: `"use client";
        import { useEffect, useState } from "react";
        function ChildA() { const [v] = useState(() => localStorage.getItem("a") ?? ""); return <div>{v}</div>; }
        function ChildB() { const [v] = useState(() => localStorage.getItem("b") ?? ""); return <div>{v}</div>; }
        function ChildC() { const [v] = useState(() => localStorage.getItem("c") ?? ""); return <div>{v}</div>; }
        function ChildD() { const [v] = useState(() => localStorage.getItem("d") ?? ""); return <div>{v}</div>; }
        function ChildE() { const [v] = useState(() => localStorage.getItem("e") ?? ""); return <div>{v}</div>; }
        export function Guards({ ready }: { readonly ready: boolean }) {
          const [mounted, setMounted] = useState(false);
          useEffect(() => { setMounted(true); }, []);
          const a = mounted === true ? <ChildA /> : null;
          const b = mounted !== false ? <ChildB /> : null;
          const c = mounted != false ? <ChildC /> : null;
          const d = !mounted || <ChildD />;
          if (!mounted || !ready) return <div>{a}{b}{c}{d}</div>;
          if (mounted === false) return null;
          return <div>{a}{b}{c}{d}<ChildE /></div>;
        }`,
    },
    {
      name: "if (mounted === true) and if (mounted !== true) guards keep unexported child silent",
      code: `"use client";
        import { useState } from "react";
        function ChildA() { const [v] = useState(() => localStorage.getItem("a") ?? ""); return <div>{v}</div>; }
        function ChildB() { const [v] = useState(() => localStorage.getItem("b") ?? ""); return <div>{v}</div>; }
        export function PageA({ ready }: { readonly ready: boolean }) {
          const [mounted, setMounted] = useState<boolean | null>(null);
          if (mounted === true) return <ChildA />;
          return <button onClick={() => setMounted(ready)} type="button">Show</button>;
        }
        export function PageB() {
          const [mounted, setMounted] = useState<boolean | null>(null);
          if (mounted !== true) return <button onClick={() => setMounted(true)} type="button">Show</button>;
          return <ChildB />;
        }`,
    },
    {
      name: "optional chained React?.useState stays silent",
      code: `"use client";
        import * as React from "react";
        export function OptionalReact() {
          const res = React?.useState?.(() => localStorage.getItem("k") ?? "");
          return <span>{String(Boolean(res))}</span>;
        }`,
    },
    {
      name: "N20: imported helper stays silent at single-file boundary",
      code: `"use client";
        import { useState } from "react";
        import { loadTrialDraft } from "./trial-draft";
        export function TrialForm({ trialId }: { readonly trialId: string }) {
          const [draft] = useState(() => loadTrialDraft(trialId));
          return <div>{draft.name}</div>;
        }`,
    },
    {
      name: "cyclic same-file helpers without browser read terminate cleanly",
      code: `"use client";
        import { useState } from "react";
        function ping(n: number): number { return n <= 0 ? 0 : pong(n - 1); }
        function pong(n: number): number { return n <= 0 ? 1 : ping(n - 1); }
        export function Counter() {
          const [v] = useState(() => ping(3));
          return <span>{v}</span>;
        }`,
    },
    {
      name: "test files are excluded",
      filename: "src/theme-picker.test.tsx",
      code: `"use client";
        import { useState } from "react";
        export function ThemePicker() {
          const [theme] = useState(() => localStorage.getItem("theme") ?? "light");
          return <span>{theme}</span>;
        }`,
    },
    {
      name: "story files are excluded",
      filename: "src/theme-picker.stories.tsx",
      code: `"use client";
        import { useState } from "react";
        export function ThemePicker() {
          const [theme] = useState(() => localStorage.getItem("theme") ?? "light");
          return <span>{theme}</span>;
        }`,
    },
  ],
  invalid: [
    {
      name: "N01: use client module reading localStorage in lazy useState",
      code: `"use client";
        import { useState } from "react";
        export function ThemePicker() {
          const [theme] = useState(() => localStorage.getItem("theme") ?? "system");
          return <span>{theme}</span>;
        }`,
      errors: ERRORS,
    },
    {
      name: "N02: unshadowed location.search and screen.width in useState",
      code: `"use client";
        import { useState } from "react";
        export function TransferPanel() {
          const [kind] = useState(() => (location.search.includes("between") ? "between" : "toCurrent"));
          const [wide] = useState(() => screen.width >= 1024);
          return <section>{kind}:{String(wide)}</section>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "N08: unexported local child rendered unconditionally alongside mounted gate",
      code: `"use client";
        import { useState, useSyncExternalStore } from "react";
        const subscribeNever = () => () => {};
        function FirstHint() {
          const [show] = useState(() => window.sessionStorage.getItem("hint") === null);
          return show ? <aside>Hint</aside> : null;
        }
        export function JourneyPage() {
          const onClient = useSyncExternalStore(subscribeNever, () => true, () => false);
          return <main><FirstHint />{onClient ? <div>Ready</div> : <div>Loading</div>}</main>;
        }`,
      errors: ERRORS,
    },
    {
      name: "N09: direct non-lazy expression in useState",
      code: `"use client";
        import { useState } from "react";
        export function SavedQuery() {
          const [query] = useState(typeof window !== "undefined" ? (localStorage.getItem("q") ?? "") : "");
          return <span>{query}</span>;
        }`,
      errors: ERRORS,
    },
    {
      name: "N10: guarded typeof window and window in globalThis with try/catch",
      code: `"use client";
        import { useState } from "react";
        export function ThemeBanner() {
          const [theme] = useState(() => {
            if (typeof window !== "undefined") {
              try { return localStorage.getItem("theme") ?? "light"; } catch { return "light"; }
            }
            return "light";
          });
          const [preview] = useState(() => "window" in globalThis && window.location.search.includes("preview=1"));
          return <div>{theme}:{String(preview)}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "N11: globalThis and self aliases for browser-only APIs",
      code: `"use client";
        import { useState } from "react";
        export function WorkspacePrefs() {
          const [focus] = useState(() => globalThis.localStorage.getItem("focus") ?? "");
          const [compact] = useState(() => self.matchMedia("(max-width: 768px)").matches);
          const [lang] = useState(() => new URLSearchParams(globalThis.location.search).get("lang") ?? "en");
          return <div>{focus}:{String(compact)}:{lang}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "N12: same-file helper passed by reference and hoisted below component",
      code: `"use client";
        import { useState } from "react";
        export function AudioControls() {
          const [muted] = useState(readMuted);
          return <span>{String(muted)}</span>;
        }
        function readMuted(): boolean {
          try { return window.localStorage.getItem("muted") !== "false"; } catch { return true; }
        }`,
      errors: ERRORS,
    },
    {
      name: "N13: same-file helper function and arrow const called inside lazy initializer",
      code: `"use client";
        import { useState } from "react";
        const isWideNow = (): boolean => typeof window !== "undefined" && window.matchMedia("(min-width: 1024px)").matches;
        function readUrlPage(key: string): number {
          if (typeof window === "undefined") return 1;
          return Number(new URLSearchParams(window.location.search).get(key) ?? "1") || 1;
        }
        export function PagedView({ focus, resourceKey }: { readonly focus: boolean; readonly resourceKey: string }) {
          const [page] = useState(() => readUrlPage(resourceKey));
          const [tab] = useState(() => (focus && !isWideNow() ? "transcript" : "score"));
          return <div>{tab}:{page}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "N14: multi-hop same-file helper chain",
      code: `"use client";
        import { useState } from "react";
        function readStorage(key: string): string | null {
          try { return globalThis.localStorage.getItem(key); } catch { return null; }
        }
        function readPreference(slug: string): string {
          return readStorage(\`cart-window.\${slug}\`) ?? "7d";
        }
        function rememberedWindow(slug: string): string {
          return readPreference(slug);
        }
        export function CartsWindow({ slug }: { readonly slug: string }) {
          const [windowRange] = useState(() => rememberedWindow(slug));
          return <span>{windowRange}</span>;
        }`,
      errors: ERRORS,
    },
    {
      name: "N15: useReducer third-arg initializer by ref and inline arrow",
      code: `"use client";
        import { useReducer } from "react";
        function reducer(state: { room: string }) { return state; }
        function initialState(fallback: string) {
          const search = typeof window === "undefined" ? "" : window.location.search;
          return { room: new URLSearchParams(search).get("room") ?? fallback };
        }
        export function AppStoreProvider() {
          const [state] = useReducer(reducer, "main", initialState);
          const [inlineState] = useReducer(reducer, undefined, () => ({
            room: typeof window === "undefined" ? "main" : (new URLSearchParams(window.location.search).get("room") ?? "main"),
          }));
          return <div>{state.room}:{inlineState.room}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "N16: hoisted local const and let variable read by useState",
      code: `"use client";
        import { useState } from "react";
        export function SavedFilter() {
          const initial = typeof window !== "undefined" ? (localStorage.getItem("filter") ?? "all") : "all";
          const [filter] = useState(initial);
          let fallback = "all";
          if (typeof window !== "undefined") fallback = sessionStorage.getItem("fb") ?? "all";
          const [second] = useState(fallback);
          return <div>{filter}:{second}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "N17: broad browser API surface",
      code: `"use client";
        import { useState } from "react";
        export function BrowserMetrics() {
          const [drawerOpen] = useState(() => !matchMedia("(max-width: 1279px)").matches);
          const [accent] = useState(() => getComputedStyle(document.documentElement).getPropertyValue("--accent"));
          const [cookie] = useState(() => document.cookie);
          const [locale] = useState(() => navigator.language);
          const [dpr] = useState(() => window.devicePixelRatio);
          const [hint] = useState(() => window.sessionStorage.getItem("hint") === null);
          return <div>{String(drawerOpen)}:{accent}:{cookie}:{locale}:{dpr}:{String(hint)}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS, ...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "N18: React.useState namespace and aliased useState import",
      code: `"use client";
        import * as React from "react";
        import { useState as useLocalState } from "react";
        export function AliasedState() {
          const [theme] = React.useState(() => localStorage.getItem("theme") ?? "light");
          const [lang] = useLocalState(() => navigator.language);
          return <div>{theme}:{lang}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "N19: useSyncExternalStore flag gating browser read inside useState",
      code: `"use client";
        import { useState, useSyncExternalStore } from "react";
        const subscribeNever = () => () => {};
        export function CountUp({ value }: { readonly value: number }) {
          const onClient = useSyncExternalStore(subscribeNever, () => true, () => false);
          const [counts] = useState(() => onClient && !window.matchMedia("(prefers-reduced-motion: reduce)").matches);
          return <span>{counts ? 0 : value}</span>;
        }`,
      errors: ERRORS,
    },
    {
      name: "R2-E01/E02: local object methods passed by reference to useState and useReducer",
      code: `"use client";
        import { useReducer, useState } from "react";
        const storage = { read: () => localStorage.getItem("theme") ?? "light" };
        const store = { init() { return { room: typeof window === "undefined" ? "main" : window.location.search }; } };
        function reducer(s: { room: string }) { return s; }
        export function Comp() {
          const [theme] = useState(storage.read);
          const [state] = useReducer(reducer, undefined, store.init);
          return <div>{theme}:{state.room}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "R2-E03/E04/ES08: destructured browser globals and globalThis destructuring",
      code: `"use client";
        import { useState } from "react";
        export function Comp() {
          const { innerWidth } = window;
          const [w] = useState(innerWidth);
          const { search } = typeof window !== "undefined" ? window.location : { search: "" };
          const [q] = useState(search);
          const [v] = useState(() => {
            const { localStorage: ls } = globalThis;
            return ls.getItem("k") ?? "";
          });
          return <div>{w}:{q}:{v}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "R2-E05/E06: default parameter initializers in arrow and helper",
      code: `"use client";
        import { useState } from "react";
        function readTheme(theme = localStorage.getItem("theme") ?? "light") { return theme; }
        export function Comp() {
          const [w] = useState((initial = window.innerWidth) => initial);
          const [t] = useState(readTheme);
          return <div>{w}:{t}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "R2-E17/ES04: conditional and logical helper references in useState",
      code: `"use client";
        import { useState } from "react";
        function readA() { return localStorage.getItem("a") ?? ""; }
        function readB() { return "b"; }
        export function Comp({ custom, useSaved }: { readonly custom?: () => string; readonly useSaved: boolean }) {
          const [a] = useState(useSaved ? readA : readB);
          const [b] = useState(custom ?? readA);
          return <div>{a}:{b}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "R2-ES02: local alias to globalThis",
      code: `"use client";
        import { useState } from "react";
        export function Comp() {
          const g = globalThis;
          const [v] = useState(() => g.localStorage.getItem("k") ?? "");
          return <div>{v}</div>;
        }`,
      errors: ERRORS,
    },
    {
      name: "R2-E07/E10/E14/ES05: destructured React hooks, useMemo hoisted read, and DOM observers/caches",
      code: `"use client";
        import React, { useMemo } from "react";
        const { useState } = React;
        export function Comp() {
          const [theme] = useState(() => localStorage.getItem("theme") ?? "light");
          const initial = useMemo(() => (typeof window === "undefined" ? "a" : (localStorage.getItem("k") ?? "a")), []);
          const [memoed] = useState(initial);
          const [supported] = useState(() => typeof caches !== "undefined" && typeof ResizeObserver !== "undefined");
          const [obs] = useState(() => new IntersectionObserver(() => {}));
          return <div>{theme}:{memoed}:{String(supported)}:{String(Boolean(obs))}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "Judge-2: tri-state useState(null)/useState() and null sync store compared against false still report",
      code: `"use client";
        import { useState, useSyncExternalStore } from "react";
        const sub = () => () => {};
        function PanelA() { const [v] = useState(() => localStorage.getItem("a") ?? ""); return <div>{v}</div>; }
        function PanelB() { const [v] = useState(() => localStorage.getItem("b") ?? ""); return <div>{v}</div>; }
        function PanelC() { const [v] = useState(() => localStorage.getItem("c") ?? ""); return <div>{v}</div>; }
        export function PageA() {
          const [enabled, setEnabled] = useState<boolean | null>(null);
          if (enabled === false) return null;
          return <section><button onClick={() => setEnabled(false)} type="button">Hide</button><PanelA /></section>;
        }
        export function PageB() {
          const [ready, setReady] = useState<boolean>();
          return <div><button onClick={() => setReady(false)} type="button">Off</button>{ready !== false ? <PanelB /> : null}</div>;
        }
        export function PageC() {
          const status = useSyncExternalStore(sub, () => "ready", () => null);
          if (status === false) return null;
          return <PanelC />;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "Judge-3: hoisted FunctionDeclaration after early return is not treated as mounted-gated",
      code: `"use client";
        import { useEffect, useState } from "react";
        function ClientChild() {
          const [v] = useState(() => localStorage.getItem("k") ?? "");
          return <div>{v}</div>;
        }
        export function Page() {
          const [mounted, setMounted] = useState(false);
          useEffect(() => { setMounted(true); }, []);
          if (!mounted) return <main>{renderFallback()}</main>;
          function renderFallback() {
            return <ClientChild />;
          }
          return <div>ready</div>;
        }`,
      errors: ERRORS,
    },
    {
      name: "setter called synchronously during render (directly or via local helper) disqualifies mounted gate",
      code: `"use client";
        import { useState } from "react";
        function ChildA() { const [v] = useState(() => localStorage.getItem("a") ?? ""); return <div>{v}</div>; }
        function ChildB() { const [v] = useState(() => localStorage.getItem("b") ?? ""); return <div>{v}</div>; }
        export function DirectRenderSet() {
          const [open, setOpen] = useState(false);
          if (!open) setOpen(true);
          return open ? <ChildA /> : null;
        }
        export function HelperRenderSet() {
          const [open, setOpen] = useState(false);
          const activate = () => setOpen(true);
          if (!open) activate();
          return open ? <ChildB /> : null;
        }`,
      errors: [...ERRORS, ...ERRORS],
    },
    {
      name: "known array receivers (Array.from, Array.of, Object.keys, split, chained array) report synchronous callbacks",
      code: `"use client";
        import { useState } from "react";
        export function ArrayCallbacks({ obj, csv }: { readonly obj: Record<string, string>; readonly csv: string }) {
          const [a] = useState(() => Array.from({ length: 1 }, () => localStorage.getItem("k") ?? ""));
          const [b] = useState(() => Array.of(1).map(() => window.innerWidth));
          const [c] = useState(() => Object.keys(obj).map((k) => localStorage.getItem(k) ?? ""));
          const [d] = useState(() => csv.split(",").map((k) => sessionStorage.getItem(k) ?? ""));
          const xs = [1, 2];
          const [e] = useState(() => xs.filter((n) => n > 0).map(() => window.innerHeight));
          return <div>{a.length}:{b.length}:{c.length}:{d.length}:{e.length}</div>;
        }`,
      errors: [...ERRORS, ...ERRORS, ...ERRORS, ...ERRORS, ...ERRORS],
    },
    {
      name: "computed React['useState'] call reports browser read",
      code: `"use client";
        import * as React from "react";
        export function ComputedReactHook() {
          const [v] = React["useState"](() => localStorage.getItem("k") ?? "");
          return <span>{v}</span>;
        }`,
      errors: ERRORS,
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-browser-read-in-state-init"])).resolves.toBe(2);
});
