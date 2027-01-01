import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unguarded-browser-storage.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const FILENAME = "src/components/theme-toggle.tsx";

const valid = (name: string, code: string) => ({ name, filename: FILENAME, code });
const invalid = (name: string, code: string, ...accesses: readonly string[]) => ({
  name,
  filename: FILENAME,
  code,
  errors: accesses.map((access) => ({ messageId: "unguardedStorage", data: { access } })),
});

ruleTester({ lang: "tsx" }).run("no-unguarded-browser-storage", rule, {
  valid: [
    valid("the read is caught", `export function readTheme() { try { return localStorage.getItem("theme"); } catch { return null; } }`),
    valid("a callback that runs at once is caught", `export function readAll(keys) { try { return keys.map((key) => localStorage.getItem(key)); } catch { return []; } }`),
    valid("the only caller of a private helper catches", `
      const read = () => sessionStorage.getItem("draft");
      export function readDraft() { try { return read(); } catch { return null; } }`),
    valid("callers of an exported write may catch it", `export function saveDraft(draft) { sessionStorage.setItem("draft", draft); }`),
    valid("an exported one-line write may be caught as well", `export const clearDraft = () => sessionStorage.removeItem("draft");`),
    valid("an exported write that stops early has no result", `export function saveDraft(draft) { if (!draft) return; sessionStorage.setItem("draft", draft); }`),
    ...[
      `(value) => value ? localStorage.setItem("v", value) : localStorage.removeItem("v")`,
      `() => typeof window !== "undefined" && localStorage.clear()`,
      `(value) => { if (!value) return localStorage.removeItem("v"); localStorage.setItem("v", value); return undefined; }`,
      `(value) => void localStorage.setItem("v", value)`,
    ].map((write) => valid(`an exported write has no result: ${write}`, `export const save = ${write};`)),
    valid("the callers of a memoized helper catch", `
      export function Theme() {
        const save = useCallback((theme) => { localStorage.setItem("theme", theme); }, []);
        return <button onClick={() => { try { save("dark"); } catch { warn(); } }} />;
      }`),
    valid("a cache update runs its function at once", `
      export function remember() { try { client.setQueryData(KEY, () => localStorage.getItem("run")); } catch { warn(); } }`),
    valid("an async function rejects", `export async function load() { return localStorage.getItem("token"); }`),
    valid("an unknown function may catch the error of its callback", `export const theme = attempt(() => localStorage.getItem("theme"));`),
    valid("a promise handler rejects", `export function load() { return ready.then(() => localStorage.getItem("theme")); }`),
    valid("a storage adapter leaves errors to its library", `export const adapter = { getItem: (key) => localStorage.getItem(key) };`),
    valid("a storage factory leaves errors to its library", `export const storage = createJSONStorage(() => localStorage);`),
    valid("a local object shares the name", `export function Theme({ localStorage }) { return localStorage.getItem("theme"); }`),
    valid("a type query", `export const hasStorage = typeof localStorage !== "undefined";`),
    valid("a function returned to the caller", `export function makeReader() { return () => localStorage.getItem("theme"); }`),
    valid("a private helper that nobody calls", `function read() { return localStorage.getItem("theme"); }`),
    valid("helpers that call each other end", `
      function first() { localStorage.getItem("a"); second(); }
      function second() { first(); }`),
    { name: "a test", filename: "src/theme-toggle.test.tsx", code: `localStorage.getItem("theme");` },
  ],
  invalid: [
    invalid("the first render reads", `export function Theme() { const [theme] = useState(() => localStorage.getItem("theme")); return theme; }`, "localStorage.getItem"),
    invalid("an effect writes", `export function Theme({ theme }) { useEffect(() => { window.localStorage.setItem("theme", theme); }, [theme]); return null; }`, "localStorage.setItem"),
    invalid("an effect of the React namespace writes", `export function Theme({ theme }) { React.useEffect(() => { localStorage.setItem("theme", theme); }); return null; }`, "localStorage.setItem"),
    invalid("a click writes", `export const Theme = () => <button onClick={() => { localStorage.setItem("theme", "dark"); setTheme("dark"); }} />;`, "localStorage.setItem"),
    invalid("a state updater writes", `
      export function Zoom() {
        const [zoom, setZoom] = useState(1);
        return <button onClick={() => setZoom((old) => { localStorage.setItem("zoom", String(old + 1)); return old + 1; })}>{zoom}</button>;
      }`, "localStorage.setItem"),
    invalid("one caller of a memoized helper does not catch", `
      export function Theme() {
        const save = useCallback((theme) => { localStorage.setItem("theme", theme); }, []);
        return <button onClick={() => { save("dark"); }} />;
      }`, "localStorage.setItem"),
    invalid("a memoized handler is passed on", `
      export function Theme() {
        const save = useCallback(() => { localStorage.setItem("theme", "dark"); }, []);
        return <button onClick={save} />;
      }`, "localStorage.setItem"),
    invalid("a named handler writes", `
      export function Theme() {
        const choose = () => { localStorage.setItem("theme", "dark"); };
        return <button onClick={choose} />;
      }`, "localStorage.setItem"),
    invalid("a listener reads", `
      export function Watch() {
        useEffect(() => {
          function onVisible() { refresh(sessionStorage.getItem("marker")); }
          window.addEventListener("visibilitychange", onVisible);
        }, []);
        return null;
      }`, "sessionStorage.getItem"),
    invalid("a store snapshot reads", `
      const snapshot = () => localStorage.getItem("settings");
      function readForEditing() { try { return snapshot(); } catch { return null; } }
      export const useSettings = () => [useSyncExternalStore(subscribe, snapshot), readForEditing()];`, "localStorage.getItem"),
    invalid("an exported read parses safely but reads outside", `
      export function readDraft() {
        const raw = sessionStorage.getItem("draft");
        try { return JSON.parse(raw); } catch { return null; }
      }`, "sessionStorage.getItem"),
    invalid("an exported function answers with a result", `
      export function mayReload() {
        if (sessionStorage.getItem("reloaded") === "1") return false;
        sessionStorage.setItem("reloaded", "1");
        return true;
      }`, "sessionStorage.getItem"),
    invalid("the read is exported below", `
      function readTheme() { return localStorage.getItem("theme"); }
      export { readTheme };`, "localStorage.getItem"),
    invalid("the keys are listed", `export const draftKeys = () => Object.keys(sessionStorage).filter(isDraft);`, "Object.keys(sessionStorage)"),
    invalid("a handler in catch or finally is not covered", `
      export function read() { try { return load(); } catch { return localStorage.getItem("copy"); } }`, "localStorage.getItem"),
    invalid("finally alone catches nothing", `export function read() { try { return localStorage.getItem("copy"); } finally { done(); } }`, "localStorage.getItem"),
    invalid("the module reads while it loads", `render(localStorage.getItem("lang"));`, "localStorage.getItem"),
    invalid("a later callback leaves the try", `
      export function Theme() {
        try { setTimeout(() => localStorage.removeItem("theme"), 10); } catch { report(); }
        return null;
      }`, "localStorage.removeItem"),
    invalid("each function is reported once", `
      export function Theme() {
        useEffect(() => { localStorage.removeItem("a"); localStorage.removeItem("b"); }, []);
        useEffect(() => { localStorage.removeItem("c"); }, []);
        return null;
      }`, "localStorage.removeItem", "localStorage.removeItem"),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unguarded-browser-storage"])).resolves.toBeGreaterThan(0);
});
