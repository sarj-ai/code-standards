/** @fileoverview no-unchecked-user-media-ref — the documentation and executable examples of `@sarj/no-unchecked-user-media-ref`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNCHECKED_USER_MEDIA_REF_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Check that a microphone stream is still wanted before storing it in a ref that unmount cleanup releases",
  rationale:
    "`getUserMedia` stays pending while the permission prompt is open. If the user stops or the component unmounts first, the effect cleanup has already run against an empty ref. Storing the late stream afterwards keeps the microphone on, and nothing is left to stop it. Later steps, such as opening an audio context or a socket, then run for a session that has already ended.",
  remediation:
    "Advance a session or attempt token in `start`, in the stop path and in unmount cleanup. After each `await`, compare the token before storing the stream. If it is stale, stop the late stream's tracks and return.",
  category: "correctness",
  limitations: [
    "Only `await navigator.mediaDevices.getUserMedia(...)` on the global `navigator` is inspected. The stream must be assigned to `ref.current` of a React `useRef` in the same function, either directly or through the variable that receives it. Promise callbacks and streams passed to other functions or state are not followed.",
    "Reported only when a `useEffect` or `useLayoutEffect` in the component returns a cleanup that reads the same ref and calls `getTracks()`. That cleanup can be the returned function itself, or a local function, const or `useCallback` it calls.",
    "Any `if`, `switch`, conditional or logical expression between the `await` and the store counts as a check, even when it tests something unrelated.",
  ],
  examples: [
    {
      id: "accepts-attempt-token",
      title: "Compare an attempt token before storing the stream",
      outcome: "no-match",
      files: [{
        path: "use-recorder.ts",
        source: `import { useEffect, useRef } from "react";

export function useRecorder() {
  const streamRef = useRef<MediaStream | null>(null);
  const attempt = useRef(0);
  useEffect(() => () => {
    attempt.current += 1;
    for (const track of streamRef.current?.getTracks() ?? []) track.stop();
  }, []);
  return async function start() {
    attempt.current += 1;
    const mine = attempt.current;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (attempt.current !== mine) {
      for (const track of stream.getTracks()) track.stop();
      return;
    }
    streamRef.current = stream;
  };
}
`,
      }],
      focusPath: "use-recorder.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-unchecked-late-stream",
      title: "Store a late stream after unmount cleanup has run",
      outcome: "match",
      files: [{
        path: "use-recorder.ts",
        source: `import { useEffect, useRef } from "react";

export function useRecorder() {
  const streamRef = useRef<MediaStream | null>(null);
  useEffect(() => () => {
    for (const track of streamRef.current?.getTracks() ?? []) track.stop();
  }, []);
  return async function start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  };
}
`,
      }],
      focusPath: "use-recorder.ts",
      expectedCount: 1,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
