/** @fileoverview no-unreleased-object-url-state — the documentation and executable examples of `@sarj/no-unreleased-object-url-state`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNRELEASED_OBJECT_URL_STATE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Release Blob URLs kept in React state when the state is replaced or unmounted",
  rationale:
    "A Blob URL keeps its Blob in memory until `URL.revokeObjectURL` runs. When the URL is stored in `useState`, recording again, clearing the state, a failed save that swaps the view or leaving the page drops the last reference without releasing the Blob, so every take stays alive until the tab closes. Revoking only on the success path leaves the other paths leaking.",
  remediation:
    "Keep the Blob in state and create its URL in an effect keyed on the Blob that revokes it in cleanup, or add a cleanup keyed on the stored URL that revokes it.",
  category: "correctness",
  limitations: [
    "Only `URL.createObjectURL(...)` passed directly to a React `useState` setter, alone or as a plain property of an object literal, is inspected; URLs stored through variables, refs, reducers or custom hooks are not.",
    "A `URL.revokeObjectURL` of the stored value or the same property inside a `useEffect` or `useLayoutEffect` whose dependency array lists the state counts as a release; other release paths are not recognized.",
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
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
