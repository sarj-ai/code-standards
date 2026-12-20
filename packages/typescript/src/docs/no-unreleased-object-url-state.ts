/** @fileoverview no-unreleased-object-url-state — the documentation and executable examples of `@sarj/no-unreleased-object-url-state`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNRELEASED_OBJECT_URL_STATE_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Release Blob URLs kept in React state when the state is replaced or unmounted",
  rationale:
    "A Blob URL keeps its Blob in memory until `URL.revokeObjectURL` runs. When the URL is stored in `useState`, recording again, clearing the state, a failed save that swaps the view or leaving the page drops the last reference without releasing the Blob, so every take stays alive until the tab closes. Revoking only on the success path leaves the other paths leaking. A state-keyed effect also misses URLs allocated in asynchronous continuations whose state update is discarded before commit.",
  remediation:
    "Keep the Blob in state and create its URL in an effect keyed on the Blob that revokes the exact URL it creates in cleanup. State-keyed cleanup releases committed URLs, but cannot release an abandoned state update.",
  category: "correctness",
  limitations: [
    "Inspects global `URL.createObjectURL(...)` reaching React state directly or through one stable const binding, alone or as a plain property of an object literal. Does not resolve arbitrary transfers through refs, reducers or custom hooks.",
    "A `URL.revokeObjectURL` of the stored value or the same property inside a `useEffect` or `useLayoutEffect` whose dependency array lists the state normally counts as a release. Direct setter statements publishing the URL alone or as a plain object property after a definite await in the same block, switch case or enclosing guard branch are reported even with that cleanup. More complex execution paths and intermediate allocations before commit are outside this additional diagnostic.",
  ],
  examples: [
    {
      id: "accepts-effect-owned-url",
      title: "Store the Blob and own the URL in an effect",
      outcome: "no-match",
      files: [{
        path: "take-preview.tsx",
        source: `import { useEffect, useState } from "react";

export function TakePreview({ record }: { record: () => Promise<Blob> }) {
  const [take, setTake] = useState<Blob | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (take === null) return;
    const next = URL.createObjectURL(take);
    setUrl(next);
    return () => URL.revokeObjectURL(next);
  }, [take]);
  return (
    <>
      <button onClick={async () => setTake(await record())}>Record</button>
      {url ? <audio controls src={url} /> : null}
    </>
  );
}
`,
      }],
      focusPath: "take-preview.tsx",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-uncommitted-url",
      title: "An asynchronous allocation can escape state-keyed cleanup",
      outcome: "match",
      files: [{
        path: "take-preview.tsx",
        source: `import { useEffect, useState } from "react";

export function TakePreview({ record }: { record: () => Promise<Blob> }) {
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);
  async function show() {
    const blob = await record();
    setUrl(URL.createObjectURL(blob));
  }
  return <button onClick={show}>Record</button>;
}
`,
      }],
      focusPath: "take-preview.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "rejects-uncommitted-url-property",
      title: "A guarded asynchronous preview can escape state-keyed cleanup",
      outcome: "match",
      files: [{
        path: "take-preview.tsx",
        source: `import { useEffect, useState } from "react";

export function TakePreview({ record, isMounted }: { record: () => Promise<Blob>; isMounted: () => boolean }) {
  const [take, setTake] = useState<{ url: string } | null>(null);
  useEffect(() => () => {
    if (take) URL.revokeObjectURL(take.url);
  }, [take]);
  async function show() {
    const blob = await record();
    if (isMounted()) {
      setTake({ url: URL.createObjectURL(blob) });
    }
  }
  return <button onClick={show}>Record</button>;
}
`,
      }],
      focusPath: "take-preview.tsx",
      expectedCount: 1,
      public: false,
    },
    {
      id: "rejects-url-in-state",
      title: "Store the URL in state and revoke it only after a save",
      outcome: "match",
      files: [{
        path: "take-preview.tsx",
        source: `import { useState } from "react";

export function TakePreview({ record, save }: { record: () => Promise<Blob>; save: (take: Blob) => Promise<void> }) {
  const [take, setTake] = useState<{ blob: Blob; url: string } | null>(null);
  async function stop() {
    const blob = await record();
    setTake({ blob, url: URL.createObjectURL(blob) });
  }
  async function submit() {
    if (take === null) return;
    await save(take.blob);
    URL.revokeObjectURL(take.url);
  }
  return (
    <>
      <button onClick={stop}>Record</button>
      {take ? <audio controls src={take.url} /> : null}
      <button onClick={submit}>Save</button>
    </>
  );
}
`,
      }],
      focusPath: "take-preview.tsx",
      expectedCount: 1,
      public: false,
    },
  ],
} as const satisfies RuleDocumentation;
