/** @fileoverview no-unchecked-user-media-ref — the documentation and executable examples of `@sarj/no-unchecked-user-media-ref`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNCHECKED_USER_MEDIA_REF_DOCUMENTATION = {
  defaultLevel: "error",
  summary: "Check that a media stream, LiveKit track or room is still wanted before storing it for another function to release",
  rationale:
    "`getUserMedia` and LiveKit's `createLocalAudioTrack` stay pending while the permission prompt is open, and a request for a call can take seconds. If the user hangs up or the component unmounts first, the cleanup has already run, before anything was stored. Storing the late stream, track or room afterwards keeps the microphone or the call open, and nothing is left to close it. Later steps, such as connecting the room or opening a socket, then run for a session that has already ended.",
  remediation:
    "Advance a session or attempt token in `start`, in the stop path and in unmount cleanup. After the last `await`, compare the token before creating or storing the resource. If it is stale, stop the late tracks or disconnect the room, and return.",
  category: "correctness",
  limitations: [
    "Four kinds of resource are inspected: `await navigator.mediaDevices.getUserMedia(...)` or `getDisplayMedia(...)` on the global `navigator`; `await createLocalAudioTrack(...)`, `createLocalVideoTrack(...)` or `createLocalTracks(...)`; `new Room(...)` stored after an `await`; and a connection that any other awaited function returns, such as `await connectToRoom(...)`. Tracks and rooms must come from `livekit-client`, also through `await import(\"livekit-client\")`. A connection counts when its slot is a React `useRef`, when the file calls `disconnect()`, or a function such as `disconnectRoom(...)`, on what the slot holds, and when the returned value or a property of it is stored without a wrapper.",
    "The resource must be stored in the function that acquires it, directly or through the variable that receives it, in `ref.current` of a React `useRef`, a class field, or a property of a module-level const object. Connections are followed only in a `useRef`, because a class or module often keeps one, such as a database client, for the whole process. Resources that are destructured, received as a `.then` parameter, stored only by another function, or put in state are not followed.",
    "A ref is reported only when a `useEffect` or `useLayoutEffect` in the file returns a cleanup that reads it and calls `getTracks()`, `stop()` or `disconnect()`, itself or through local functions. A class field or module property is reported only when another function in the file releases it that way and can run during the `await`, not queued behind the same lock.",
    "Only a condition that can observe a cancellation counts as a check, or a call that throws after one, such as `signal.throwIfAborted()`. It reads, for example, a ref, `signal.aborted`, or a variable or field that another function changes. A test of the awaited value, such as `if (!response.ok)`, doesn't count, and neither does React state, because the function sees the value from its own render. When the rule can't tell, as with an imported helper that isn't given the awaited value, it stays silent.",
    "A room is not reported when any `await` before the store is a `race` or is given an abort signal, its controller, or a local function that observes a cancellation. For a connection, that function must also return a value or throw: a listener that returns nothing can't stop the start. For a stream or track, only the `await` that yields it or a later one counts. Signals are recognized by name, and what aborts them isn't verified.",
    "A check after the store, there or in a local caller, counts when it releases the resource or passes it to an imported function. In the storing function, a check that returns or throws also counts if it mentions the resource or, for a room, comes before the next `await`. A `finally` counts when it always releases the resource, not inside an `if`.",
    "Whether a check before the store returns, or the stop path advances the token, isn't verified.",
    "Some safe code is still reported: an unmount cleanup that awaits the pending start, a track stopped by a timer, and a cancellation asked of an awaited object, as in `call.isEnded()`, or looked up with an awaited value, as in `left.has(call.id)`. Compare a token held in a ref or field instead.",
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
    {
      id: "accepts-token-before-room",
      scenarioId: "livekit-call",
      title: "Compare the token before creating the room, and again before storing the track",
      outcome: "no-match",
      files: [{
        path: "use-call.ts",
        source: `import { createLocalAudioTrack, type LocalAudioTrack, Room } from "livekit-client";
import { useEffect, useRef } from "react";

export function useCall(requestCall: () => Promise<{ ok: boolean; token: string; url: string }>) {
  const roomRef = useRef<Room | null>(null);
  const micRef = useRef<LocalAudioTrack | null>(null);
  const attempt = useRef(0);
  useEffect(() => () => {
    attempt.current += 1;
    micRef.current?.stop();
    void roomRef.current?.disconnect();
  }, []);
  return async function start() {
    attempt.current += 1;
    const mine = attempt.current;
    const call = await requestCall();
    if (!call.ok || attempt.current !== mine) return;
    const room = new Room();
    roomRef.current = room;
    await room.connect(call.url, call.token);
    const track = await createLocalAudioTrack();
    if (attempt.current !== mine) {
      track.stop();
      return;
    }
    micRef.current = track;
    await room.localParticipant.publishTrack(track);
  };
}
`,
      }],
      focusPath: "use-call.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "rejects-unchecked-room-and-track",
      scenarioId: "livekit-call",
      title: "Test only the awaited reply, then store the room and the microphone track",
      outcome: "match",
      files: [{
        path: "use-call.ts",
        source: `import { createLocalAudioTrack, type LocalAudioTrack, Room } from "livekit-client";
import { useEffect, useRef } from "react";

export function useCall(requestCall: () => Promise<{ ok: boolean; token: string; url: string }>) {
  const roomRef = useRef<Room | null>(null);
  const micRef = useRef<LocalAudioTrack | null>(null);
  useEffect(() => () => {
    micRef.current?.stop();
    void roomRef.current?.disconnect();
  }, []);
  return async function start() {
    const call = await requestCall();
    if (!call.ok) return;
    const room = new Room();
    roomRef.current = room;
    await room.connect(call.url, call.token);
    const track = await createLocalAudioTrack();
    micRef.current = track;
    await room.localParticipant.publishTrack(track);
  };
}
`,
      }],
      focusPath: "use-call.ts",
      expectedCount: 2,
      public: true,
    },
    {
      id: "rejects-late-room-from-helper",
      scenarioId: "room-from-helper",
      title: "The visitor leaves while a helper connects, and the call stays open",
      outcome: "match",
      files: [{
        path: "use-support-call.ts",
        source: `import { useEffect, useRef } from "react";
import { connectToRoom, type CallRoom } from "./call-room";

export function useSupportCall() {
  const roomRef = useRef<CallRoom | null>(null);
  const attempt = useRef(0);
  useEffect(() => () => {
    attempt.current += 1;
    void roomRef.current?.disconnect();
  }, []);
  return async function start(token: string) {
    const room = await connectToRoom(token);
    roomRef.current = room;
  };
}
`,
      }],
      focusPath: "use-support-call.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-checked-room-from-helper",
      scenarioId: "room-from-helper",
      title: "Close a room that the helper returns too late",
      outcome: "no-match",
      files: [{
        path: "use-support-call.ts",
        source: `import { useEffect, useRef } from "react";
import { connectToRoom, type CallRoom } from "./call-room";

export function useSupportCall() {
  const roomRef = useRef<CallRoom | null>(null);
  const attempt = useRef(0);
  useEffect(() => () => {
    attempt.current += 1;
    void roomRef.current?.disconnect();
  }, []);
  return async function start(token: string) {
    attempt.current += 1;
    const mine = attempt.current;
    const room = await connectToRoom(token);
    if (attempt.current !== mine) {
      void room.disconnect();
      return;
    }
    roomRef.current = room;
  };
}
`,
      }],
      focusPath: "use-support-call.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
