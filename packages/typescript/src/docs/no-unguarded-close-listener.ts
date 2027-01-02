/** @fileoverview no-unguarded-close-listener — the documentation and executable examples of `@sarj/no-unguarded-close-listener`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNGUARDED_CLOSE_LISTENER_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Guard close and disconnect listeners on replaceable connections and recorders against stale instances",
  rationale:
    "When a component, hook, class, or module stores a replaceable connection or recorder instance (LiveKit `Room`, `WebSocket`, `EventSource`, `MediaRecorder`, or `SpeechRecognition`) in a mutable slot and attaches a close, disconnect, stop, end, or error listener that mutates shared state or invokes shared teardown without checking that the event still belongs to the active instance (and without detaching the listener before teardown), two state-machine failures follow. First, because `disconnect()`, `close()`, `stop()`, and `abort()` emit their close/stop/end events asynchronously (and superseded `EventSource` streams can still deliver in-flight `error` events), a superseded instance can flip a newly restarted session from `connecting` or `connected` to `ended` or tear down the live connection. Even functional state updaters such as `setPhase((p) => (p === \"connecting\" || p === \"connected\" ? \"ended\" : p))` still clobber a restarted session because the new attempt is already `connecting`. Second, when an error path calls teardown and writes `failed` or `error`, the delayed close event fires moments later and overwrites the failure state with `ended` or `idle`, hiding the error banner and retry action.",
  remediation:
    "Guard the listener against stale instances before mutating shared state or calling teardown: compare the active slot against the listener's instance (`if (roomRef.current !== room) return;` or `if (wsRef.current !== ws) return;`), check a generation token or cancellation flag invalidated during teardown (`if (stale()) return;` or `if (cancelled) return;`), or detach the listener before tearing down (`room.off(RoomEvent.Disconnected, onDisconnected)`, `ws.onclose = null`, `recorder.onstop = null`, or `{ signal: controller.signal }`).",
  category: "correctness",
  requiresTypeInformation: false,
  limitations: [
    "Tracks replaceable LiveKit `Room` (`livekit-client` and `@livekit/rtc-node`), `WebSocket`, `EventSource`, `MediaRecorder`, and `SpeechRecognition` / `webkitSpeechRecognition` instances stored in a mutable slot (React ref, mutable class field, module object property, or outer variable) or created inside a re-runnable `useEffect` whose cleanup closes the resource. Constant single-use instances (such as `readonly` class fields or `useState(() => new Room())`), standalone factory functions without a mutable slot, `HTMLMediaElement` / `Audio` `ended` listeners, and pure logging or Promise-resolution listeners are intentionally ignored.",
    "Recognizes instance identity checks (`slot !== instance`, `slot === instance`, functional updater checks such as `current.recorder === recorder`), generation/token/stale predicates (`stale()`, `gen !== genRef.current`, `cancelled`, `disposed`), per-instance closed flags (`if (closed) return; closed = true;`), and listener detachment (`removeAllListeners`, `off`, `removeEventListener`, `onclose = null`, `onstop = null`, or `{ signal }`).",
    "When a listener calls a generation/token predicate such as `if (stale(token)) return;`, the rule treats it as guarded and does not prove across helper boundaries whether every teardown path increments the backing token. Ensure teardown invalidates the token before calling `disconnect()` or `close()`, or also check instance identity.",
  ],
  examples: [
    {
      id: "unguarded-room-disconnected",
      title: "Do not mutate shared call phase in an unguarded Room Disconnected listener",
      outcome: "match",
      files: [{
        path: "src/use-voice-call.ts",
        source: `import { Room, RoomEvent } from "livekit-client";
import { useCallback, useRef, useState } from "react";

type Phase = "idle" | "connecting" | "connected" | "ended" | "failed";

export function useVoiceCall() {
  const [phase, setPhase] = useState<Phase>("idle");
  const roomRef = useRef<Room | null>(null);

  const teardown = useCallback(() => {
    const room = roomRef.current;
    roomRef.current = null;
    void room?.disconnect();
  }, []);

  const start = useCallback(async (url: string, token: string) => {
    teardown();
    setPhase("connecting");
    const room = new Room();
    roomRef.current = room;
    room.on(RoomEvent.Disconnected, () => {
      setPhase((current) => (current === "connecting" || current === "connected" ? "ended" : current));
    });
    try {
      await room.connect(url, token);
      setPhase("connected");
    } catch {
      teardown();
      setPhase("failed");
    }
  }, [teardown]);

  return { phase, start, teardown };
}
`,
      }],
      focusPath: "src/use-voice-call.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "guarded-room-disconnected",
      title: "Verify the active room reference before mutating state on Disconnected",
      outcome: "no-match",
      files: [{
        path: "src/use-voice-call.ts",
        source: `import { Room, RoomEvent } from "livekit-client";
import { useCallback, useRef, useState } from "react";

type Phase = "idle" | "connecting" | "connected" | "ended" | "failed";

export function useVoiceCall() {
  const [phase, setPhase] = useState<Phase>("idle");
  const roomRef = useRef<Room | null>(null);

  const teardown = useCallback(() => {
    const room = roomRef.current;
    roomRef.current = null;
    void room?.disconnect();
  }, []);

  const start = useCallback(async (url: string, token: string) => {
    teardown();
    setPhase("connecting");
    const room = new Room();
    roomRef.current = room;
    room.on(RoomEvent.Disconnected, () => {
      if (roomRef.current !== room) return;
      roomRef.current = null;
      setPhase("ended");
    });
    try {
      await room.connect(url, token);
      setPhase("connected");
    } catch {
      teardown();
      setPhase("failed");
    }
  }, [teardown]);

  return { phase, start, teardown };
}
`,
      }],
      focusPath: "src/use-voice-call.ts",
      expectedCount: 0,
      public: true,
    },
    {
      id: "unguarded-websocket-close",
      title: "Do not clear shared socket state from an unguarded WebSocket close listener",
      outcome: "match",
      scenarioId: "websocket",
      files: [{
        path: "src/socket-controller.ts",
        source: `const STATE: { open: boolean; socket: WebSocket | null } = { open: false, socket: null };

export function connectSocket(url: string): void {
  closeSocket();
  const socket = new WebSocket(url);
  STATE.socket = socket;
  socket.addEventListener("close", () => {
    STATE.open = false;
    STATE.socket = null;
  });
}

export function closeSocket(): void {
  const socket = STATE.socket;
  STATE.socket = null;
  STATE.open = false;
  socket?.close();
}
`,
      }],
      focusPath: "src/socket-controller.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "guarded-websocket-close",
      title: "Check instance identity before clearing shared WebSocket state",
      outcome: "no-match",
      scenarioId: "websocket",
      files: [{
        path: "src/socket-controller.ts",
        source: `const STATE: { open: boolean; socket: WebSocket | null } = { open: false, socket: null };

export function connectSocket(url: string): void {
  closeSocket();
  const socket = new WebSocket(url);
  STATE.socket = socket;
  socket.addEventListener("close", () => {
    if (STATE.socket !== socket) return;
    STATE.open = false;
    STATE.socket = null;
  });
}

export function closeSocket(): void {
  const socket = STATE.socket;
  STATE.socket = null;
  STATE.open = false;
  socket?.close();
}
`,
      }],
      focusPath: "src/socket-controller.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
