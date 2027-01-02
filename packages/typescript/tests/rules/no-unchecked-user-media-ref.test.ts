import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unchecked-user-media-ref.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const filename = "src/components/use-microphone.ts";
const slotError = (kind: "room" | "stream" | "track", slot: string, end = "the call ends") =>
  ({ messageId: "noUncheckedUserMediaRef" as const, data: { kind, slot, end } });

const resourceError = (kind: "connection" | "room" | "stream" | "track", ref: string) => slotError(kind, `${ref}.current`, "the component unmounts");

const error = (ref: string) => resourceError("stream", ref);

const call = (body: string, { imports = `import { createLocalAudioTrack, Room } from "livekit-client";`, helpers = "" } = {}) =>
  `import { useCallback, useEffect, useRef } from "react";
${imports}
${helpers}
export function useCall({ requestCall, room: name, session }) {
  const roomRef = useRef<Room | null>(null);
  const micRef = useRef<LocalAudioTrack | null>(null);
  const attemptRef = useRef(0);
  const teardown = useCallback(() => {
    attemptRef.current += 1;
    micRef.current?.stop();
    micRef.current = null;
    const live = roomRef.current;
    roomRef.current = null;
    live?.disconnect().catch(() => undefined);
  }, []);
  useEffect(() => teardown, [teardown]);
${body}
  return start;
}
`;

const room = (guard: string, options?: Parameters<typeof call>[1]) => call(`  const start = async (options) => {
    const attempt = attemptRef.current;
    const voided = () => attemptRef.current !== attempt;
    const ticket = await requestCall(name);
${guard}
    const live = new Room();
    roomRef.current = live;
    await live.connect(ticket.url, ticket.token);
  };`, options);

const mic = (before: string, after = "", options?: Parameters<typeof call>[1]) => call(`  const start = async () => {
    const attempt = attemptRef.current;
    const voided = () => attemptRef.current !== attempt;
    const track = await createLocalAudioTrack();
${before}
    micRef.current = track;
${after}
  };`, options);

const RELEASE = `  function release() {
    for (const track of streamRef.current?.getTracks() ?? []) track.stop();
    streamRef.current = null;
  }
  useEffect(() => release, []);`;

const hook = (body: string, imports = `import { useEffect, useRef } from "react";`) => `${imports}

export function useMicrophone() {
  const streamRef = useRef<MediaStream | null>(null);
${body}
}
`;

ruleTester().run("no-unchecked-user-media-ref", rule, {
  valid: [
    {
      name: "an attempt token is compared after the await",
      filename,
      code: hook(`  const attempt = useRef(0);
${RELEASE}
  useEffect(() => () => {
    attempt.current += 1;
  }, []);
  async function start() {
    attempt.current += 1;
    const mine = attempt.current;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (attempt.current !== mine) {
      for (const track of stream.getTracks()) track.stop();
      return;
    }
    streamRef.current = stream;
  }
  return start;`),
    },
    {
      name: "no unmount cleanup releases the ref",
      filename,
      code: hook(`  async function start() {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "the cleanup releases another ref",
      filename,
      code: hook(`  const otherRef = useRef<MediaStream | null>(null);
  useEffect(() => () => {
    for (const track of otherRef.current?.getTracks() ?? []) track.stop();
  }, []);
  async function start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
    },
    {
      name: "the cleanup reads the ref but does not stop tracks",
      filename,
      code: hook(`  useEffect(() => () => {
    streamRef.current = null;
  }, []);
  async function start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
    },
    {
      name: "a local navigator shadows the browser API",
      filename,
      code: hook(`${RELEASE}
  async function start(navigator: { mediaDevices: { getUserMedia(constraints: object): Promise<MediaStream> } }) {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
    },
    {
      name: "a local window shadows window.navigator.mediaDevices.getUserMedia",
      filename,
      code: hook(`${RELEASE}
  async function start(window: { navigator: { mediaDevices: { getUserMedia(constraints: object): Promise<MediaStream> } } }) {
    const stream = await window.navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
    },
    {
      name: "the stream is published from a promise callback, not after await",
      filename,
      code: hook(`${RELEASE}
  function start() {
    void navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
      streamRef.current = stream;
    });
  }
  return start;`),
    },
    {
      name: "the stream is stored before the await",
      filename,
      code: hook(`${RELEASE}
  async function start(stream: MediaStream) {
    streamRef.current = stream;
    await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "a ref that is not from React useRef",
      filename,
      code: hook(`  const holder = { current: null as MediaStream | null };
  useEffect(() => () => {
    for (const track of holder.current?.getTracks() ?? []) track.stop();
  }, []);
  async function start() {
    holder.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "files without a React import are skipped",
      filename,
      code: `const streamRef = { current: null as MediaStream | null };
export async function start() {
  streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
}
`,
    },
    {
      name: "test files are skipped",
      filename: "src/components/use-microphone.test.ts",
      code: hook(`${RELEASE}
  async function start() {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "a local function reads the token before the room is stored",
      filename,
      code: room(`    if (voided()) return;`),
    },
    {
      name: "a check that wraps the store",
      filename,
      code: mic(`    if (voided()) track.stop(); else`),
    },
    {
      name: "a logical check around the store",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    attemptRef.current === attempt && (roomRef.current = new Room());
    return ticket;
  };`),
    },
    {
      name: "a switch on the token",
      filename,
      code: room(`    switch (attemptRef.current - attempt) {
      case 0: break;
      default: return;
    }`),
    },
    {
      name: "the check result is computed after the await",
      filename,
      code: room(`    const stale = voided();
    if (!ticket.ok || stale) return;`),
    },
    {
      name: "a local async function checks the token and its result is tested",
      filename,
      code: room(`    const allowed = await confirm();
    if (!allowed.ok) return;
    async function confirm() {
      await ticket.ready();
      return { ok: !voided() };
    }`),
    },
    {
      name: "an outer let that a newer start changes",
      filename,
      code: room(`    if (active !== name) return;`, { helpers: `let active = "";
export const activate = (next: string) => { active = next; };` }),
    },
    {
      name: "a let that the effect cleanup changes",
      filename,
      code: call(`  const start = () => {};
  useEffect(() => {
    let cancelled = false;
    const open = async () => {
      const track = await createLocalAudioTrack();
      if (cancelled) return track.stop();
      micRef.current = track;
    };
    void open();
    return () => {
      cancelled = true;
    };
  }, []);`),
    },
    {
      name: "an abort signal from the caller",
      filename,
      code: room(`    if (options.signal?.aborted) return;`),
    },
    {
      name: "the abort signal of an awaited value",
      filename,
      code: room(`    if (ticket.aborted) return;`),
    },
    {
      name: "a mutable session object from the props",
      filename,
      code: room(`    if (session.closed) return;`),
    },
    {
      name: "a function from the props may be a cancellation check",
      filename,
      code: room(`    if (!requestCall.isCurrent(attempt)) return;`),
    },
    {
      name: "an imported helper may be a cancellation check",
      filename,
      code: room(`    if (isStale(attempt)) return;`, { imports: `import { Room } from "livekit-client";
import { isStale } from "./attempts";` }),
    },
    {
      name: "an imported store may report the cancellation",
      filename,
      code: room(`    if (calls.getState().ended) return;`, { imports: `import { Room } from "livekit-client";
import { calls } from "./calls";` }),
    },
    {
      name: "a ref method given the awaited value",
      filename,
      code: room(`    if (attemptRef.current.has(ticket.id)) return;`),
    },
    {
      name: "the token is passed to a helper with the awaited value",
      filename,
      code: room(`    if (isStale(ticket, attemptRef.current)) return;`, { imports: `import { Room } from "livekit-client";
import { isStale } from "./attempts";` }),
    },
    {
      name: "throwIfAborted stops a cancelled start",
      filename,
      code: room(`    options.signal.throwIfAborted();`),
    },
    {
      name: "an imported assertion on the attempt",
      filename,
      code: room(`    assertCurrent(attempt);`, { imports: `import { Room } from "livekit-client";
import { assertCurrent } from "./attempts";` }),
    },
    {
      name: "a local function throws when the start is stale",
      filename,
      code: room(`    const guard = () => { if (voided()) throw new Error("stale"); };
    guard();`),
    },
    {
      name: "the last await is a local function that throws when the start is stale",
      filename,
      code: room(`    const settle = async () => { await ticket.ready(); if (voided()) throw new Error("stale"); };
    await settle();`),
    },
    {
      name: "the request rejects on the caller's abort signal",
      filename,
      code: call(`  const start = async (controller: AbortController) => {
    const response = await fetch(name, { signal: controller.signal });
    const ticket = await response.json();
    roomRef.current = new Room(ticket);
  };`),
    },
    {
      name: "a late track is stopped right after the store",
      filename,
      code: mic("", `    if (voided()) {
      track.stop();
      return;
    }`),
    },
    {
      name: "a late track is released through a local function after the store",
      filename,
      code: mic("", `    if (voided()) teardown();`),
    },
    {
      name: "a late track is handed to an imported release function",
      filename,
      code: mic("", `    if (voided()) return closeTrack(track);`, { imports: `import { createLocalAudioTrack } from "livekit-client";
import { closeTrack } from "./tracks";` }),
    },
    {
      name: "the error handler stops a track that is checked before publishing",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    let track: LocalAudioTrack | undefined;
    try {
      track = await createLocalAudioTrack();
      if (attemptRef.current !== attempt) return track.stop();
      await roomRef.current?.localParticipant.publishTrack(track);
      micRef.current = track;
    } catch {
      track?.stop();
    }
  };`),
    },
    {
      name: "the cleanup reaches the track before it is stored",
      filename,
      code: call(`  let track: LocalAudioTrack | undefined;
  useEffect(() => () => track?.stop(), []);
  const start = async () => {
    const attempt = attemptRef.current;
    track = await createLocalAudioTrack();
    if (attemptRef.current !== attempt) return;
    await roomRef.current?.localParticipant.publishTrack(track);
    micRef.current = track;
  };`),
    },
    {
      name: "the awaits run in a branch that returns or in the other branch",
      filename,
      code: call(`  const start = async (mode: string) => {
    if (mode === "phone") {
      await requestCall(name);
      return;
    }
    if (mode === "chat") {
      await requestCall(mode);
    } else {
      roomRef.current = new Room();
    }
  };`),
    },
    {
      name: "the check precedes an await in a branch that returns",
      filename,
      code: room(`    if (voided()) return;
    if (!ticket.ok) {
      await ticket.report();
      return;
    }`),
    },
    {
      name: "the room is stored before any await",
      filename,
      code: call(`  const start = async () => {
    const live = new Room();
    live.on("disconnected", () => live.removeAllListeners());
    roomRef.current = live;
    await live.connect(name);
  };`),
    },
    {
      name: "Room and createLocalAudioTrack from another module",
      filename,
      code: mic("", `    await track.ready();
    roomRef.current = new Room();`, { imports: `import { Track } from "livekit-client";
import { createLocalAudioTrack, Room } from "./livekit";` }),
    },
    {
      name: "Room from another dynamic import",
      filename,
      code: call(`  const start = async () => {
    const { Room } = await import("./livekit");
    roomRef.current = new Room();
  };`, { imports: `import { Track } from "livekit-client";` }),
    },
    {
      name: "another livekit-client class and function",
      filename,
      code: call(`  const start = async () => {
    micRef.current = await createAudioAnalyser(name);
    roomRef.current = new LocalAudioTrack();
  };`, { imports: `import { createAudioAnalyser, LocalAudioTrack } from "livekit-client";` }),
    },
    {
      name: "the cleanup writes the ref without reading it",
      filename,
      code: hook(`  useEffect(() => () => {
    observer.disconnect();
    streamRef.current = null;
  }, []);
  async function start() {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "only a nested function awaits before the room is stored",
      filename,
      code: call(`  const start = () => {
    const warm = async () => { await requestCall(name); };
    void warm();
    roomRef.current = new Room();
  };`),
    },
    {
      name: "both branches of the check end the function",
      filename,
      code: mic(`    if (voided()) {
      track.stop();
      return;
    } else {
      micRef.current = track;
      return;
    }`),
    },
    {
      name: "a conditional value",
      filename,
      code: mic(`    micRef.current = voided() ? null : track;`),
    },
    {
      name: "a module counter that only start advances",
      filename,
      code: call(`  const start = async () => {
    generation += 1;
    const mine = generation;
    const ticket = await requestCall(name);
    if (mine !== generation) return;
    roomRef.current = new Room(ticket);
  };`, { helpers: "let generation = 0;" }),
    },
    {
      name: "a local let that an event handler changes",
      filename,
      code: room(`    let ended = false;
    ticket.on("end", () => { ended = true; });
    await ticket.ready();
    if (ended) return;`),
    },
    {
      name: "a property that shares its name with the awaited value",
      filename,
      code: room(`    const id = options.ticket;
    await ticket.ready();
    if (session.isClosed(id)) return;`),
    },
    {
      name: "a value that is computed from itself",
      filename,
      code: room(`    let cursor = name;
    cursor = cursor.slice(1);
    if (session.has(cursor)) return;`),
    },
    {
      name: "the cleanup only reads the ref",
      filename,
      code: hook(`  useEffect(() => () => {
    console.warn(streamRef.current?.id);
  }, []);
  async function start() {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "the finally after the store always disconnects the room",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    live.on("end", () => { return report(); });
    try {
      await live.connect(ticket.url);
    } finally {
      roomRef.current = null;
      await live.disconnect();
    }
  };`),
    },
    {
      name: "the finally around the store always stops the track",
      filename,
      code: call(`  const start = async () => {
    let track;
    try {
      track = await createLocalAudioTrack();
      micRef.current = track;
      await requestCall(name);
    } finally {
      track?.stop();
    }
  };`),
    },
    {
      name: "the finally releases the room through teardown",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    try {
      await live.connect(ticket.url);
    } finally {
      teardown();
    }
  };`),
    },
    {
      name: "a fallback track that is checked before the store",
      filename,
      code: call(`  const start = async (early) => {
    const attempt = attemptRef.current;
    const track = early ?? (await createLocalAudioTrack());
    if (attemptRef.current !== attempt) return track.stop();
    micRef.current = track;
  };`),
    },
    {
      name: "the track only decides which value is stored",
      filename,
      code: call(`  const start = async () => {
    const label = (await createLocalAudioTrack()) ? name : null;
    micRef.current = label;
  };`),
    },
    {
      name: "an imported mutable object holds the token",
      filename,
      code: room(`    if (callState.token !== attempt) return;`, { imports: `import { Room } from "livekit-client";
import { callState } from "./call-state";` }),
    },
    {
      name: "a lazily imported module answers the check",
      filename,
      code: room(`    if (!attempts.isCurrent(attempt)) return;`, { helpers: `const attempts = await import("./attempts");` }),
    },
    {
      name: "a local function given the awaited value also reads the token",
      filename,
      code: room(`    const refused = (answer) => !answer.ok || voided();
    if (refused(ticket)) return;`),
    },
    {
      name: "the last await is the cancellation check itself",
      filename,
      code: room(`    const wasLeft = async () => { await ticket.ready(); return voided(); };
    if (await wasLeft()) return;`),
    },
    {
      name: "the abort signal goes by another name",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const either = AbortSignal.any([session.signal, AbortSignal.timeout(5000)]);
    const response = await fetch(name, { signal: either });
    roomRef.current = new Room(response);
  };`),
    },
    {
      name: "the abort signal sits in an options constant",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const options = { signal: session.signal };
    const response = await fetch(name, options);
    roomRef.current = new Room(response);
  };`),
    },
    {
      name: "the request races a promise that settles on leaving",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const ticket = await Promise.race([requestCall(name), session.left]);
    if (ticket === null) return;
    roomRef.current = new Room();
  };`),
    },
    {
      name: "invariant throws when the token changed",
      filename,
      code: room(`    invariant(attemptRef.current === attempt, "left");`, { imports: `import { Room } from "livekit-client";
import invariant from "tiny-invariant";` }),
    },
    {
      name: "the room is checked after the store and before it connects",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    if (attemptRef.current !== attempt) return;
    await live.connect(ticket.url);
  };`),
    },
    {
      name: "a late check hands the connected room over and returns",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    await live.connect(ticket.url);
    if (attemptRef.current !== attempt) {
      await closeCall({ live });
      return;
    }
  };`, { imports: `import { Room } from "livekit-client";
import { closeCall } from "./calls";` }),
    },
    {
      name: "a late check hands the track over and throws",
      filename,
      code: mic("", `    if (voided()) {
      closeTrack(micRef);
      throw new Error("left");
    }`),
    },
    {
      name: "the caller checks and tears down after a nested function stored the track",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const publish = async () => {
      micRef.current = await createLocalAudioTrack();
    };
    await publish();
    if (attemptRef.current !== attempt) teardown();
  };`),
    },
    {
      name: "a promise callback after the store checks and tears down",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    await live.connect(ticket.url).finally(() => {
      if (attemptRef.current !== attempt) teardown();
    });
  };`),
    },
    {
      name: "a late check releases every track by reference",
      filename,
      code: mic("", `    if (voided()) track.forEach(stopTrack);`, { imports: `import { createLocalAudioTrack } from "livekit-client";`, helpers: `const stopTrack = (item) => item.stop();` }),
    },
    {
      name: "the finally hands the room to an imported release function",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    try {
      await live.connect(ticket.url);
    } finally {
      await closeRoom(live);
    }
  };`),
    },
    {
      name: "the ref stores only a property of the track",
      filename,
      code: call(`  const start = async () => {
    const track = await createLocalAudioTrack();
    micRef.current = track.mediaStreamTrack.label;
    track.stop();
  };`),
    },
    {
      name: "the ref is filled before the track is replaced",
      filename,
      code: call(`  const start = async (early) => {
    let track = early;
    micRef.current = track;
    track = await createLocalAudioTrack();
    track.stop();
  };`),
    },
    {
      name: "only a handler stores the room",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    const live = new Room(ticket);
    live.on("connected", () => { roomRef.current = live; });
  };`),
    },
    {
      name: "the ref stores a function that opens the microphone",
      filename,
      code: call(`  const start = async () => {
    micRef.current = async () => {
      await createLocalAudioTrack();
    };
  };`),
    },
    {
      name: "a function that returns the release is not an effect",
      filename,
      code: hook(`  const release = () => streamRef.current?.getTracks().forEach((track) => track.stop());
  session.onClose(() => release);
  async function start() {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "a function inside the effect returns the release",
      filename,
      code: hook(`  const release = () => streamRef.current?.getTracks().forEach((track) => track.stop());
  useEffect(() => {
    session.register(() => { return release; });
  }, []);
  async function start() {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
    },
    {
      name: "a promise callback stops the late track itself",
      filename,
      code: mic("", `    await session.publish(track).finally(() => {
      if (voided()) track.stop();
    });`),
    },
    {
      name: "a handler awaits between the store and the check",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    live.on("connected", async () => { await session.ping(); });
    if (attemptRef.current !== attempt) return;
    await live.connect(ticket.url);
  };`),
    },
    {
      name: "another property of the ref is written",
      filename,
      code: call(`  const start = async () => {
    await requestCall(name);
    roomRef.spare = new Room();
  };`),
    },
    {
      name: "the holder comes from another hook",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`).replace("useRef<MediaStream | null>(null)", "useStreamStore()"),
    },
    {
      name: "the late code follows a branch for the current start",
      filename,
      code: call(`  const start = async (ticket) => {
    const attempt = attemptRef.current;
    await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    await live.connect(ticket.url);
    if (attemptRef.current === attempt) { session.ring.stop(); return; }
    await live.disconnect();
  };`),
    },
    {
      name: "the else of a branch for the current start hands the room to an imported function",
      filename,
      code: call(`  const start = async (ticket) => {
    const attempt = attemptRef.current;
    await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    await live.connect(ticket.url);
    if (attemptRef.current === attempt) session.ring.stop(); else await closeRoom(live);
  };`),
    },
    {
      name: "a while loop tests the token",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    while (attemptRef.current === attempt) {
      const live = new Room(ticket);
      roomRef.current = live;
      if (await live.connect(ticket.url)) break;
    }
  };`),
    },
    {
      name: "a for loop tests the token",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    for (let tries = 0; tries < 3 && attemptRef.current === attempt; tries += 1) {
      const live = new Room(ticket);
      roomRef.current = live;
      if (await live.connect(ticket.url)) break;
    }
  };`),
    },
    {
      name: "a do loop waits and tests the token before the store",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    let ticket;
    do ticket = await requestCall(name);
    while (ticket.isBusy && attemptRef.current === attempt);
    const live = new Room(ticket);
    roomRef.current = live;
  };`),
    },
    {
      name: "the request is given a function that compares the token",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(() => attemptRef.current === attempt);
    const live = new Room(ticket);
    roomRef.current = live;
  };`),
    },
    {
      name: "the request is given the token test as an option",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const ticket = await requestCall({ isCurrent: () => attemptRef.current === attempt });
    const live = new Room(ticket);
    roomRef.current = live;
  };`),
    },
    {
      name: "the request is given a named token test",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const isCurrent = () => attemptRef.current === attempt;
    const ticket = await requestCall(isCurrent);
    const live = new Room(ticket);
    roomRef.current = live;
  };`),
    },
    {
      name: "the request is given the whole controller",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const controller = new AbortController();
    session.onClose(() => controller.abort());
    const ticket = await requestCall(controller);
    const live = new Room(ticket);
    roomRef.current = live;
  };`),
    },
    {
      name: "a hook makes the request cancellable",
      filename,
      code: call(`  const settle = useCancellablePromise();
  const start = async () => {
    const ticket = await settle(requestCall(name));
    roomRef.current = new Room(ticket);
  };`),
    },
    {
      name: "publishing the track is given a signal",
      filename,
      code: call(`  const start = async (signal) => {
    const track = await createLocalAudioTrack();
    await session.publish(track, { signal });
    micRef.current = track;
  };`),
    },
  ],
  invalid: [
    {
      name: "the whole message for a ref, which consumers' baselines hash",
      filename,
      code: room(""),
      errors: [{ message: "This room is stored in `roomRef.current` after an `await` without checking that the session is still current. If the user stops or the component unmounts during the `await`, the cleanup has already run and nothing closes the late room. Check a session token after the last `await`, before creating or storing the room. When it is stale, stop the track or stream, or `disconnect()` the room, and return. Store a track before awaiting `publishTrack`." }],
    },
    {
      name: "the stream is stored right after the await and a returned function releases it",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
      errors: [error("streamRef")],
    },
    {
      name: "a session object built from the stream after another await, with inline cleanup",
      filename,
      code: hook(`  const capture = useRef<{ stream: MediaStream; context: AudioContext } | null>(null);
  useEffect(() => () => {
    const active = capture.current;
    if (!active) return;
    for (const track of active.stream.getTracks()) track.stop();
    void active.context.close();
  }, []);
  async function open(stream: MediaStream) {
    return { stream, context: new AudioContext() };
  }
  async function start() {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      capture.current = await open(stream);
    } catch {
      return;
    }
  }
  return start;`),
      errors: [error("capture")],
    },
    {
      name: "cleanup delegated through useCallback functions and a later assignment",
      filename,
      code: hook(`  const teardownAudio = useCallback(() => {
    for (const track of streamRef.current?.getTracks() ?? []) track.stop();
    streamRef.current = null;
  }, []);
  const teardown = useCallback(() => {
    teardownAudio();
  }, [teardownAudio]);
  useEffect(() => () => teardown(), [teardown]);
  async function start() {
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      return;
    }
    streamRef.current = stream;
    streamRef.current = stream;
  }
  return start;`, `import { useCallback, useEffect, useRef } from "react";`),
      errors: [error("streamRef")],
    },
    {
      name: "renamed and namespace React imports",
      filename,
      code: `import * as React from "react";
import { useRef as useBox } from "react";

export function useMicrophone() {
  const streamRef = useBox<MediaStream | null>(null);
  React.useLayoutEffect(() => {
    return () => streamRef.current?.getTracks().forEach((track) => track.stop());
  }, []);
  return async () => {
    streamRef.current = await navigator.mediaDevices.getUserMedia({ audio: true });
  };
}
`,
      errors: [error("streamRef")],
    },
    {
      name: "window.navigator.mediaDevices.getUserMedia without a session check",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    const stream = await window.navigator.mediaDevices.getUserMedia({ audio: true });
    streamRef.current = stream;
  }
  return start;`),
      errors: [error("streamRef")],
    },
    {
      name: "globalThis.navigator.mediaDevices.getUserMedia without a session check",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    streamRef.current = await globalThis.navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
      errors: [error("streamRef")],
    },
    {
      name: "self.navigator.mediaDevices.getUserMedia without a session check",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    streamRef.current = await self.navigator.mediaDevices.getUserMedia({ audio: true });
  }
  return start;`),
      errors: [error("streamRef")],
    },
    {
      name: "a check of the awaited value is not a cancellation check",
      filename,
      code: room(`    if (!ticket.ok || ticket.url === null) return;`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a check on values parsed from the awaited value",
      filename,
      code: room(`    const parsed = TicketSchema.safeParse(ticket);
    const token = parsed.success ? parsed.data.token : null;
    if (token === null || ERRORS.has(ticket.error)) return;`, { helpers: `const ERRORS = new Set(["busy"]);
const TicketSchema = createSchema();` }),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "an imported helper that is given only the awaited value",
      filename,
      code: room(`    if (!isUsable(ticket)) return;`, { imports: `import { Room } from "livekit-client";
import { isUsable } from "./tickets";` }),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "an assertion on the awaited value",
      filename,
      code: room(`    assertUsable(ticket);`, { imports: `import { Room } from "livekit-client";
import { assertUsable } from "./tickets";` }),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a local function throws without reading the token",
      filename,
      code: room(`    const guard = () => { if (!ticket.ok) throw new Error("busy"); };
    guard();`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a local function reads the token without throwing",
      filename,
      code: room(`    const log = () => { report(attemptRef.current); };
    log();`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a constant, a global and a prop value are not cancellation checks",
      filename,
      code: room(`    if (mode === "off" || !navigator.onLine || Number.EPSILON === ticket || name === "") return;`, { helpers: `const mode = "on";`, imports: `import { Room } from "livekit-client";` }),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a local let that only this function writes",
      filename,
      code: room(`    let token = null;
    token = ticket.token;
    if (token === null) return;`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the token was compared before the last await",
      filename,
      code: room(`    if (voided()) return;
    await ticket.ready();`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a comparison computed before the last await is an old snapshot",
      filename,
      code: room(`    const stale = voided();
    await ticket.ready();
    if (stale) return;`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the only check sits in a branch that returns",
      filename,
      code: room(`    if (ticket === null) {
      if (!voided()) report("failed");
      return;
    }`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a timeout signal is not a cancellation",
      filename,
      code: call(`  const start = async () => {
    const response = await fetch(name, { signal: AbortSignal.timeout(5000) });
    if (!response.ok) return;
    roomRef.current = new Room();
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a parameter of a function declaration is not that function",
      filename,
      code: `import { useEffect, useRef } from "react";
import { Room } from "livekit-client";

export function useCall(requestCall: () => Promise<{ ok: boolean }>) {
  const roomRef = useRef<Room | null>(null);
  useEffect(() => () => void roomRef.current?.disconnect(), []);
  return async () => {
    const ticket = await requestCall();
    if (!ticket.ok) return;
    roomRef.current = new Room();
  };
}
`,
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a room created early but stored after it connects",
      filename,
      code: call(`  const start = async () => {
    const live = new Room();
    await live.connect(name);
    roomRef.current = live;
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "Room destructured from a dynamic import",
      filename,
      code: call(`  const start = async () => {
    const { RoomEvent, Room: LiveRoom } = await import("livekit-client");
    const live = new LiveRoom();
    roomRef.current = live;
  };`, { imports: "" }),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "Room read from a dynamically imported namespace",
      filename,
      code: call(`  const start = async () => {
    const kit = await import("livekit-client");
    roomRef.current = new kit.Room();
  };`, { imports: "" }),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the track is stored without a check",
      filename,
      code: mic(""),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "the signal of an earlier request doesn't cover the microphone prompt",
      filename,
      code: call(`  const start = async (signal: AbortSignal) => {
    await fetch(name, { signal });
    micRef.current = await createLocalAudioTrack();
  };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "tracks from a namespace import",
      filename,
      code: call(`  const start = async () => {
    micRef.current = await LiveKit.createLocalTracks({ audio: true });
  };`, { imports: `import * as LiveKit from "livekit-client";` }),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a video track",
      filename,
      code: call(`  const start = async () => {
    micRef.current = await createLocalVideoTrack();
  };`, { imports: `import { createLocalVideoTrack } from "livekit-client";` }),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "the track is stored only after publishing it",
      filename,
      code: mic(`    if (voided()) {
      track.stop();
      return;
    }
    await roomRef.current?.localParticipant.publishTrack(track);`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a late check that doesn't release the track",
      filename,
      code: mic("", `    if (voided()) return;`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a late check of the ref that was just written",
      filename,
      code: mic("", `    await track.ready();
    if (micRef.current !== track) {
      track.stop();
      return;
    }
    if (track.muted) track.stop();`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a check in the error handler doesn't cover the success path",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    try {
      micRef.current = await createLocalAudioTrack();
    } catch {
      if (attemptRef.current === attempt) teardown();
    }
  };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "the cleanup calls the latest teardown through a ref",
      filename,
      code: `import { useEffect, useRef } from "react";
import { createLocalAudioTrack } from "livekit-client";

export function useMicrophone() {
  const micRef = useRef<LocalAudioTrack | null>(null);
  const teardown = () => micRef.current?.stop();
  const teardownRef = useRef(teardown);
  useEffect(() => () => teardownRef.current(), []);
  return async () => {
    micRef.current = await createLocalAudioTrack();
  };
}
`,
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a screen capture stored without a check",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    streamRef.current = await navigator.mediaDevices.getDisplayMedia({ video: true });
  }
  return start;`),
      errors: [resourceError("stream", "streamRef")],
    },
    {
      name: "a test of the stream itself is not a session check",
      filename,
      code: hook(`${RELEASE}
  async function start() {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (stream.getAudioTracks().length === 0) return;
    streamRef.current = stream;
  }
  return start;`),
      errors: [error("streamRef")],
    },
    {
      name: "a check in a nested handler",
      filename,
      code: room(`    ticket.on("end", () => { if (voided()) report("ended"); });`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "throwIfAborted in a nested handler",
      filename,
      code: room(`    ticket.on("end", () => { options.signal.throwIfAborted(); });`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "throwIfAborted runs before the last await",
      filename,
      code: room(`    options.signal.throwIfAborted();
    await ticket.ready();`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a late check of the room that was just stored",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    await live.connect(ticket.url);
    if (live.remoteParticipants.size === 0) await live.disconnect();
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the last await is the condition around the store",
      filename,
      code: call(`  const start = async () => {
    if (await requestCall(name)) {
      roomRef.current = new Room();
    }
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a logical check of the awaited value",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    ticket.ok && (roomRef.current = new Room());
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a recursive local function that never reads the token",
      filename,
      code: room(`    function settled(left) { return left > 0 && settled(left - 1); }
    if (settled(3)) return;`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a local function that tests its own parameter",
      filename,
      code: room(`    const usable = (candidate) => candidate.ok;
    if (!usable(ticket)) return;`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a late check that only logs the track",
      filename,
      code: mic("", `    await publish(track);
    if (voided()) console.warn(track.sid);`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "the finally releases something else",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    try {
      await live.connect(ticket.url);
    } finally {
      micRef.current?.stop();
    }
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the finally only clears the ref and stops a timer",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    try {
      await live.connect(ticket.url);
    } finally {
      roomRef.current = null;
      session.timer.stop();
    }
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the finally disconnects only after a failure",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    let failed = true;
    try {
      await live.connect(ticket.url);
      failed = false;
    } finally {
      if (failed) await live.disconnect();
    }
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the try starts after another await",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    await live.connect(ticket.url);
    try {
      await live.startAudio();
    } finally {
      await live.disconnect();
    }
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a return comes before the try",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    if (ticket.url === null) return;
    try {
      await live.connect(ticket.url);
    } finally {
      await live.disconnect();
    }
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the try with the finally is in a branch",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    if (ticket.url) {
      try {
        await live.connect(ticket.url);
      } finally {
        await live.disconnect();
      }
    }
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the try with the finally is in a handler",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    live.on("end", () => { try { report(); } finally { live.disconnect(); } });
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the finally ran before the store",
      filename,
      code: call(`  const start = async () => {
    const live = new Room();
    try {
      await live.prepare(name);
    } finally {
      live.disconnect();
    }
    roomRef.current = live;
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a track that falls back to a prompt with ??",
      filename,
      code: call(`  const start = async (early) => {
    const track = early ?? (await createLocalAudioTrack());
    micRef.current = track;
  };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a track that falls back to a prompt with ||",
      filename,
      code: call(`  const start = async (early) => {
    const track = early || (await createLocalAudioTrack());
    micRef.current = track;
  };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a track in the branch of a conditional",
      filename,
      code: call(`  const start = async (early) => {
    const track = early ? early : await createLocalAudioTrack();
    micRef.current = track;
  };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a fallback stored directly",
      filename,
      code: call(`  const start = async (early) => {
    micRef.current = early ?? (await createLocalAudioTrack());
  };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a prepared room or a new one is not a session check",
      filename,
      code: call(`  const preparedRef = useRef(null);
  const start = async () => {
    await requestCall(name);
    const live = preparedRef.current ?? new Room();
    roomRef.current = live;
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a local parser that uses a module schema is not a cancellation check",
      filename,
      code: room(`    const reply = parseReply(await ticket.json());
    if (!reply.ok) return;`, { helpers: `const ReplySchema = createSchema();
const parseReply = (raw) => ReplySchema.parse(raw);` }),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "an unrelated late condition passes the room on",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    if (feedIsOn()) listenForWords(live);
    await live.connect(ticket.url);
  };`, { imports: `import { Room } from "livekit-client";
import { feedIsOn, listenForWords } from "./feed";` }),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a late check returns after connecting without closing the room",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    const live = new Room();
    roomRef.current = live;
    await live.connect(ticket.url);
    if (attemptRef.current !== attempt) return;
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the caller's late check releases something else",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const publish = async () => {
      micRef.current = await createLocalAudioTrack();
    };
    await publish();
    if (attemptRef.current !== attempt) session.timer.stop();
  };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "the caller checks before the nested function runs",
      filename,
      code: call(`  const start = async () => {
    const attempt = attemptRef.current;
    const publish = async () => {
      micRef.current = await createLocalAudioTrack();
    };
    if (attemptRef.current !== attempt) teardown();
    await publish();
  };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "another function checks and tears down",
      filename,
      code: call(`  const start = async () => {
    micRef.current = await createLocalAudioTrack();
  };
  const refresh = () => { if (session.closed) teardown(); };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a nested handler before the store checks and tears down",
      filename,
      code: mic(`    track.on("muted", () => { if (voided()) teardown(); });`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a name that ends in race but is no race",
      filename,
      code: room(`    const trace = await ticket.trace(name);`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a callback tests the items of the awaited value",
      filename,
      code: room(`    if (!ticket.tools.some((tool) => tool.ready)) return;`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a parser hands the awaited value to a second parser",
      filename,
      code: room(`    if (!isValid(ticket)) return;`, { helpers: `const TicketSchema = createSchema();
const matches = (raw) => TicketSchema.safeParse(raw).success;
const isValid = (raw) => matches(raw);` }),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a handler runs start and another function checks",
      filename,
      code: call(`  const start = async () => {
    micRef.current = await createLocalAudioTrack();
  };
  const retry = () => { start(); };
  const refresh = () => { if (attemptRef.current === 0) teardown(); };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "another function calls something else and then checks",
      filename,
      code: call(`  const start = async () => {
    micRef.current = await createLocalAudioTrack();
  };
  const refresh = () => {
    session.ping();
    if (attemptRef.current === 0) teardown();
  };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a configured global is read",
      filename,
      code: room(`    if (document.hidden) return;`),
      languageOptions: { globals: { document: "readonly" } },
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a loop counts its tries only",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    for (let tries = 0; tries < 3; tries += 1) {
      const live = new Room(ticket);
      roomRef.current = live;
      if (await live.connect(ticket.url)) break;
    }
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "an endless for loop has no test",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    for (;;) {
      const live = new Room(ticket);
      roomRef.current = live;
      if (await live.connect(ticket.url)) break;
    }
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a do loop tests the token after the store",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name);
    do {
      const live = new Room(ticket);
      roomRef.current = live;
      if (await live.connect(ticket.url)) break;
    } while (attemptRef.current === attempt);
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a while loop tests the token before the await in its body",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    while (attemptRef.current === attempt) {
      const ticket = await requestCall(name);
      roomRef.current = new Room(ticket);
    }
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the request is given a callback that observes nothing",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const ticket = await requestCall((reply) => reply.ok);
    const live = new Room(ticket);
    roomRef.current = live;
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the request's error handler tears down",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const ticket = await requestCall(name, () => teardown());
    const live = new Room(ticket);
    roomRef.current = live;
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "a local function that reads a ref is awaited, not handed over",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const load = async () => { attemptRef.current; };
    const ticket = await load();
    const live = new Room(ticket);
    roomRef.current = live;
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the awaited method belongs to an object that was given the token test",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const client = createClient(() => attemptRef.current === attempt);
    const ticket = await client.requestCall(name);
    const live = new Room(ticket);
    roomRef.current = live;
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the signal only ends an await before the track is opened",
      filename,
      code: call(`  const start = async (signal) => {
    await requestCall(name, { signal });
    micRef.current = await createLocalAudioTrack();
  };`),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "a handler of another event tears down on an error message",
      filename,
      code: mic("", `    session.on("message", (event) => {
      const message = decode(event.data);
      if (message.error) teardown();
    });`, { imports: `import { createLocalAudioTrack } from "livekit-client";
import { decode } from "./decode";` }),
      errors: [resourceError("track", "micRef")],
    },
    {
      name: "the signal is a constant timeout",
      filename,
      code: call(`  const start = async (handler) => {
    const attempt = attemptRef.current;
    const signal = AbortSignal.timeout(5000);
    const ticket = await requestCall(name, { signal });
    const live = new Room(ticket);
    roomRef.current = live;
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the request is given a callback that only reads a prop",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name, { onRetry: () => report(session.id) });
    roomRef.current = new Room(ticket);
  };`),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the request races a timeout",
      filename,
      code: call(`  const start = async () => {
    const ticket = await raceWithTimeout(requestCall(name));
    roomRef.current = new Room(ticket);
  };`, { imports: `import { Room } from "livekit-client";\nimport { raceWithTimeout } from "./race";` }),
      errors: [resourceError("room", "roomRef")],
    },
    {
      name: "the request is given the address of the signalling server",
      filename,
      code: call(`  const start = async () => {
    const ticket = await requestCall(name, signalUrl);
    roomRef.current = new Room(ticket);
  };`, { imports: `import { Room } from "livekit-client";\nimport { signalUrl } from "./config";` }),
      errors: [resourceError("room", "roomRef")],
    },
  ],
});

const LEAVE = `    SLOT.generation += 1;
    const room = SLOT.room;
    SLOT.room = null;
    room?.disconnect();`;

const JOIN = `    leave();
    const mine = SLOT.generation;
    const kit = await import("livekit-client");`;

const STORE = `    const room = new kit.Room();
    SLOT.room = room;`;

interface CallCase {
  readonly leave?: string;
  readonly helpers?: string;
  readonly imports?: string;
}

const asField = (code: string) => code.replaceAll("SLOT.", "this.#").replaceAll("OWNER", "this").replaceAll(/\b(?=(?:leave|isStale|isCurrent)\()/gu, "this.");

const sessionsInFieldsAndObject = (body: string, { helpers = "", imports = "", leave = LEAVE }: CallCase = {}) => [
  { slot: (name: string) => `this.#${name}`, code: `${imports}
${helpers}
export class Call {
  #generation = 0;
  #joining = null;
  #lock = new Mutex();
  #mic: LocalAudioTrack | null = null;
  #other = new Mutex();
  #room: Room | null = null;
  #signal = AbortSignal.timeout(9000);
  #timer = createTimer();
  isStale(mine: number): boolean;
  isStale(mine: number) { return mine !== this.#generation; }
  isCurrent = (mine: number) => mine === this.#generation;
  async join(ticket: Ticket, signal: AbortSignal) {
${asField(body)}
  }
  async leave() {
${asField(leave)}
  }
}
` },
  { slot: (name: string) => `CALL.${name}`, code: `${imports}
${helpers}
const CALL: Session = { generation: 0, mic: null, room: null, timer: createTimer() };
const isStale = (mine: number) => mine !== CALL.generation;
function isCurrent(mine: number) { return mine === CALL.generation; }
export async function join(ticket: Ticket, signal: AbortSignal) {
${body.replaceAll("SLOT.", "CALL.").replaceAll("OWNER", "CALL")}
}
export async function leave() {
${leave.replaceAll("SLOT.", "CALL.").replaceAll("OWNER", "CALL")}
}
` },
];

const silent = (name: string, body: string, options?: CallCase) =>
  sessionsInFieldsAndObject(body, options).map(({ code, slot }) => ({ name: `${slot("room")}: ${name}`, filename: "src/lib/call.ts", code }));

const reported = (name: string, body: string, options?: CallCase & { kind?: "stream" | "track" }) =>
  sessionsInFieldsAndObject(body, options).map(({ code, slot }) => ({
    name: `${slot("room")}: ${name}`,
    filename: "src/lib/call.ts",
    code,
    errors: [slotError(options?.kind ?? "room", slot(options?.kind === undefined ? "room" : "mic"))],
  }));

const field = (name: string, code: string) => ({ name, filename: "src/lib/call.ts", code: `import { Room } from "livekit-client";\n${code}` });

ruleTester().run("no-unchecked-user-media-ref in class fields and module objects", rule, {
  valid: [
    ...silent("the token is compared before the store", `${JOIN}
    if (mine !== SLOT.generation) return;
${STORE}`),
    ...silent("a helper compares the token before the store", `${JOIN}
    if (isStale(mine)) return;
${STORE}`),
    ...silent("a helper that is given an awaited value compares the token", `${JOIN}
    const reply = await ticket.ready();
    if (isStale(mine, reply)) return;
${STORE}`),
    ...silent("the late check disconnects the room", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (mine !== SLOT.generation) await room.disconnect();`),
    ...silent("the late check leaves", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (isStale(mine)) leave();`),
    ...silent("the late check leaves in its else branch", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (isCurrent(mine)) announce("live"); else leave();`),
    ...silent("a logical late check leaves", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    mine === SLOT.generation || leave();`),
    ...silent("the late check compares a status", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (SLOT.generation === CLOSED) leave();`, { helpers: `const CLOSED = -1;` }),
    ...silent("the late check hands the slot over", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (isStale(mine)) return closeRoom(SLOT.room);`),
    ...silent("the late check also leaves for another reason", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (isCurrent(mine) || ticket.isOver) leave();`),
    ...silent("the late check also compares two local values", `${JOIN}
${STORE}
    const wanted = ticket.url;
    await room.connect(wanted);
    if (room.url === wanted && isStale(mine)) leave();`),
    ...silent("the other function only hands its owner to another release", `${JOIN}
${STORE}`, { leave: "    SLOT.timer.stop(OWNER);" }),
    ...silent("the late check releases another name of the room", `${JOIN}
${STORE}
    const live = room;
    await live.connect(ticket.url);
    if (isStale(mine)) await live.disconnect();`),
    ...silent("the late check hands the room to an imported function without returning", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (mine !== SLOT.generation) await closeRoom(room);`),
    ...silent("the late throw reaches a catch that releases the slot", `${JOIN}
    try {
  ${STORE}
      await room.connect(ticket.url);
      if (isStale(mine)) throw new DOMException("left", "AbortError");
    } catch (error) {
      await SLOT.room?.disconnect();
      throw error;
    }`),
    ...silent("the other function waits for the join first", `${JOIN}
${STORE}`, { leave: "    await SLOT.joining?.catch(() => undefined);\n    await SLOT.room?.disconnect();" }),
    ...["then", "finally"].flatMap((method) => silent(`the other function releases in a ${method} of the join`, `${JOIN}
${STORE}`, { leave: `    return SLOT.joining.${method}(() => SLOT.room?.disconnect());` })),
    ...silent("the late branch of a conditional releases", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    return isCurrent(mine) ? SLOT.timer.start() : leave();`),
    ...silent("both functions run in one queue", `    return SLOT.lock.runExclusive(async () => {
${JOIN}
${STORE}
    });`, { leave: "    return SLOT.lock.runExclusive(async () => { await SLOT.room?.disconnect(); });" }),
    ...silent("the late check hands the slot's owner over", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (isStale(mine)) return closeCall(OWNER);`),
    ...silent("the finally leaves", `${JOIN}
${STORE}
    try {
      await room.connect(ticket.url);
    } finally {
      leave();
    }`),
    ...silent("the room is stored before any await", `    const room = new Room();
    SLOT.room = room;
    await room.connect(ticket.url);`, { imports: `import { Room } from "livekit-client";` }),
    ...silent("the request is given a signal from the slot's owner", `    const reply = await fetch(ticket.url, { signal: SLOT.signal });
    SLOT.room = new Room(reply);`, { imports: `import { Room } from "livekit-client";` }),
    ...silent("no other function releases the room", `${JOIN}
${STORE}`, { leave: "    SLOT.generation += 1;" }),
    ...silent("the other function only clears the slot", `${JOIN}
${STORE}`, { leave: "    SLOT.timer.stop(SLOT.room = null);" }),
    ...silent("the other function reads the slot and stops a timer", `${JOIN}
${STORE}`, { leave: "    if (SLOT.room !== null) SLOT.timer.stop();" }),
    ...silent("a callback reads the slot and stops a timer", `${JOIN}
${STORE}`, { leave: "    later(() => { if (SLOT.room !== null) SLOT.timer.stop(); });" }),
    ...silent("the other function reads the room without releasing it", `${JOIN}
${STORE}`, { leave: "    SLOT.room?.startAudio();" }),
    ...silent("only the function that stores the room releases it", `    SLOT.room?.disconnect();
    const kit = await import("livekit-client");
${STORE}`, { leave: "    SLOT.generation += 1;" }),
    ...silent("the slot holds a name", `    const kit = await import("livekit-client");
    SLOT.room = ticket.room;`),
    field("the caller disconnects the room that it got back", `const CALL = { room: null, token: 0 };
export async function start(url: string) {
  const token = ++CALL.token;
  const live = await openRoom(url);
  if (token !== CALL.token) { await live.disconnect(); return; }
  announce("live");
}
async function openRoom(url: string) {
  await load();
  const room = new Room();
  CALL.room = room;
  await room.connect(url);
  return room;
}
export function end() { CALL.token += 1; CALL.room?.disconnect(); }`),
    field("named steps run in one queue, and the release waits in its caller", `class Call {
  #room: Room | null = null;
  #mic: Room | null = null;
  #pending = null;
  #run(step: Step) { return queue.add(step); }
  join() { return this.#run(() => this.#open()); }
  leave() { return this.#run(() => this.#close()); }
  async stop() { await this.#pending; this.#drop(); }
  async #open() { await load(); this.#room = new Room(); }
  async preview() { this.#drop(); await load(); this.#mic = new Room(); }
  #close() { this.#room?.disconnect(); }
  #drop() { this.#mic?.disconnect(); }
}`),
    field("the constructor stores the room", `class Call {
  #room: Room;
  constructor() { this.#room = new Room(); }
  async join(url: string) { await this.#room.connect(url); }
  leave() { this.#room.disconnect(); }
}`),
    field("another class with the same field releases it", `class Call {
  room: Room | null = null;
  async join() { await load(); this.room = new Room(); }
}
class Other {
  room: Room | null = null;
  leave() { this.room?.disconnect(); }
}`),
    field("a nested function has its own this", `class Call {
  room: Room | null = null;
  async join() { await load(); this.room = new Room(); }
  leave() { return function (this: Other) { this.room?.disconnect(); }; }
}`),
    field("the slot's object can be replaced", `let CALL = { room: null };
export async function join() { await load(); CALL.room = new Room(); }
export function leave() { CALL.room?.disconnect(); }`),
    field("the object comes from another module", `import { CALL } from "./call";
export async function join() { await load(); CALL.room = new Room(); }
export function leave() { CALL.room?.disconnect(); }`),
    field("the object belongs to one run of a function", `export function open() {
  const CALL = { room: null };
  return { async join() { await load(); CALL.room = new Room(); }, leave() { CALL.room?.disconnect(); } };
}`),
    field("the object is made by a function", `const CALL = createStore({ room: null });
export async function join() { await load(); CALL.room = new Room(); }
export function leave() { CALL.room?.disconnect(); }`),
    field("another property of the object is released", `const CALL = { room: null, old: null };
export async function join() { await load(); CALL.room = new Room(); }
export function leave() { CALL.old?.disconnect(); }`),
    field("a method of the object is the late check's release", `const CALL = { generation: 0, room: null, leave() { CALL.generation += 1; CALL.room?.disconnect(); } };
export async function join(url: string) {
  const mine = CALL.generation;
  await load();
  const room = new Room();
  CALL.room = room;
  await room.connect(url);
  if (mine !== CALL.generation) CALL.leave();
}`),
    field("a class field of unknown origin is tested", `class Call extends Base {
  room: Room | null = null;
  async join() { await load(); if (this.closed) return; this.room = new Room(); }
  leave() { this.room?.disconnect(); }
}`),
  ],
  invalid: [
    ...reported("the room is stored right after the library loads", `${JOIN}
${STORE}
    await room.connect(ticket.url);`),
    ...reported("the late check returns without closing the room", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (isStale(mine)) return false;`),
    ...reported("handlers and a late check leave only while the call is current", `${JOIN}
${STORE}
    room.on("lost", () => { if (mine === SLOT.generation && room.isEmpty) leave(); });
    room.on("closed", () => { if (!isStale(mine)) leave(); });
    room.on("empty", () => { if (room.isEmpty && mine === SLOT.generation) leave(); });
    room.on("ended", () => { mine !== SLOT.generation || leave(); });
    await room.connect(ticket.url);
    if (isCurrent(mine)) leave();`),
    ...reported("the finally clears the slot and stops something else", `${JOIN}
${STORE}
    try {
      await room.connect(ticket.url);
    } finally {
      SLOT.timer.stop();
      SLOT.room = null;
    }`),
    ...reported("code after the current branch releases nothing", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (isCurrent(mine)) { SLOT.timer.stop(); return; }
    announce("left");`),
    ...reported("code after a current branch that goes on also runs while current", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (isCurrent(mine)) announce("live");
    SLOT.timer.stop();`),
    ...reported("the late check hands the room to a local function that keeps it", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (isStale(mine)) note(room);`, { helpers: "const note = (room) => console.warn(room.name);" }),
    ...reported("a catch releases, but the late check returns", `${JOIN}
${STORE}
    try {
      await room.connect(ticket.url);
      if (isStale(mine)) return false;
    } catch { leave(); }`),
    ...reported("a handler throws outside the catch that releases", `${JOIN}
${STORE}
    try {
      room.on("live", () => { if (isStale(mine)) throw new Error("left"); });
      await room.connect(ticket.url);
    } catch { leave(); }`),
    ...reported("the late throw reaches no catch that releases", `${JOIN}
    try { await ticket.ready(); } catch { SLOT.timer.stop(); }
${STORE}
    try {
      await room.connect(ticket.url);
      if (isStale(mine)) throw new Error("left");
    } catch (error) { announce(error); }`),
    ...reported("the other function awaits the slot itself before the release", `${JOIN}
${STORE}`, { leave: "    await SLOT.room?.startAudio();\n    await SLOT.room?.disconnect();" }),
    ...reported("the other function releases in a then of the slot itself", `${JOIN}
${STORE}`, { leave: "    return SLOT.room?.startAudio().then(() => SLOT.room?.disconnect());" }),
    ...reported("the current branch of a conditional releases", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    return isCurrent(mine) ? leave() : SLOT.timer.start();`),
    ...reported("the other function awaits only after the release", `${JOIN}
${STORE}`, { leave: "    SLOT.room?.disconnect();\n    await SLOT.joining;" }),
    ...reported("the functions run in two queues", `    return SLOT.lock.runExclusive(async () => {
${JOIN}
${STORE}
    });`, { leave: "    return SLOT.other.runExclusive(async () => { await SLOT.room?.disconnect(); });" }),
    ...reported("a late check of the slot's own value", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (SLOT.room !== room) await room.disconnect();`),
    ...reported("a recursive helper never compares the token", `${JOIN}
${STORE}
    await room.connect(ticket.url);
    if (settled(3)) leave();`, { helpers: "function settled(left: number): boolean { return left > 0 && settled(left - 1); }" }),
    ...reported("a constant set that is given the awaited value", `${JOIN}
    const reply = await ticket.ready();
    if (ERRORS.has(reply)) return;
${STORE}`, { helpers: `const ERRORS = new Set(["busy"]);` }),
    ...reported("an aliased class from a static import", `    const reply = await ticket.ready();
    SLOT.room = new LiveRoom(reply);`, { imports: `import { Room as LiveRoom } from "livekit-client";` }),
    ...reported("the other function releases through a local function", `${JOIN}
${STORE}`, { leave: "    close(SLOT.room);", helpers: "const close = (room) => room?.disconnect();" }),
    ...reported("a microphone track", "    SLOT.mic = await createLocalAudioTrack();", {
      imports: `import { createLocalAudioTrack } from "livekit-client";`, kind: "track", leave: "    SLOT.mic?.stop();" }),
    ...reported("a microphone stream", "    SLOT.mic = await navigator.mediaDevices.getUserMedia({ audio: true });", {
      kind: "stream", leave: "    for (const track of SLOT.mic?.getTracks() ?? []) track.stop();" }),
    {
      ...field("public fields, an arrow function field and an exported object", `export const CALL = { room: null };
export const join = async () => { await load(); CALL.room = new Room(); };
export const leave = () => CALL.room?.disconnect();
class Call {
  room: Room | null = null;
  join = async () => { await load(); this.room = new Room(); };
  leave = () => this.room?.disconnect();
}`),
      errors: [slotError("room", "CALL.room"), slotError("room", "this.room")],
    },
    {
      ...field("a finally calls a method that only clears the slot", `class Call {
  room: Room | null = null;
  async join(url: string) {
    await load();
    const room = new Room();
    this.room = room;
    try { await room.connect(url); } finally { this.reset(); }
  }
  reset() { this.timer.stop(); this.room = null; }
  leave() { this.room?.disconnect(); }
}`),
      errors: [slotError("room", "this.room")],
    },
    {
      ...field("only one caller of the release waits", `class Call {
  room: Room | null = null;
  async join() { await load(); this.room = new Room(); }
  async stop() { await this.joining; this.drop(); }
  hangUp() { this.drop(); }
  drop() { this.room?.disconnect(); }
}`),
      errors: [slotError("room", "this.room")],
    },
    {
      ...field("event handlers and module subscriptions are no queue", `const CALL = { room: null };
const MIC = { room: null };
export function listen(bus: Bus) {
  bus.on("join", async () => { await load(); CALL.room = new Room(); });
  bus.on("leave", () => { CALL.room?.disconnect(); });
}
subscribe(async () => { await load(); MIC.room = new Room(); });
subscribe(() => { MIC.room?.disconnect(); });`),
      errors: [slotError("room", "CALL.room"), slotError("room", "MIC.room")],
    },
    {
      ...field("a field method that is given the awaited value", `class Call {
  room: Room | null = null;
  async join() { const reply = await load(); if (!this.accepts(reply)) return; this.room = new Room(); }
  leave() { this.room?.disconnect(); }
}`),
      errors: [slotError("room", "this.room")],
    },
    {
      ...field("a method tests the awaited value against a fixed field", `class Call {
  limit = 3;
  room: Room | null = null;
  accepts(reply: Reply) { return reply.size < this.limit; }
  async join() { const reply = await load(); if (!this.accepts(reply)) return; this.room = new Room(); }
  leave() { this.room?.disconnect(); }
}`),
      errors: [slotError("room", "this.room")],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unchecked-user-media-ref"])).resolves.toBeGreaterThan(0);
});

const HELPER = { imports: 'import { connectToRoom, disconnectRoom } from "./room";' };
const connecting = (name: string, body: string, options: { imports?: string; helpers?: string } = {}) =>
  ({ name, filename: "src/use-call.ts", code: call(`  const start = async () => {\n${body}\n  };`, { ...HELPER, ...options }) });
const late = (name: string, body: string, options?: { imports?: string; helpers?: string }) =>
  ({ ...connecting(name, body, options), errors: [resourceError("connection", "roomRef")] });
const OPENED = "    const room = await connectToRoom(name);";
const ATTEMPT = "    const attempt = attemptRef.current;";
const STALE = "attempt !== attemptRef.current";

const startsRoom = (name: string, start: string, helpers = "") => ({ name, filename: "src/use-call.ts", code: `import { useEffect, useRef } from "react";
import { Room } from "livekit-client";
import { callStore, fetchToken, retry } from "./calls";
export function useCall(id) {
  const roomRef = useRef(null);
  const attemptRef = useRef(0);
  useEffect(() => () => { attemptRef.current += 1; void roomRef.current?.disconnect(); }, []);
  ${helpers}
  return async () => {
    const attempt = ++attemptRef.current;
${start}
    const room = new Room();
    roomRef.current = room;
    await room.connect("wss://example.test", "token");
  };
}` });

ruleTester().run("no-unchecked-user-media-ref for a connection that a helper opens", rule, {
  valid: [
    startsRoom("a retried callback gives up through the function it is handed", `    await retry(async (bail) => { if (${STALE}) { bail(new Error("stale")); } await 0; });`),
    startsRoom("a callback calls a local function that throws", `    await fetchToken({ onResponse: () => { assertCurrent(attempt); } });`,
      `function assertCurrent(attempt) { if (${STALE}) throw new Error("stale"); }`),
    startsRoom("a promise is rejected for a late start", `    await new Promise((resolve, reject) => { const timer = setInterval(() => { if (${STALE}) { clearInterval(timer); reject(new Error("stale")); } }, 50); setTimeout(resolve, 500); });`),
    startsRoom("an awaited local function asks an imported store", `    if (!(await isWanted())) return;`,
      "async function isWanted() { await 0; return callStore.getState().activeCall === id; }"),
    startsRoom("an awaited local function returns no token for a late start", `    const token = await tokenFor();
    if (token === null) return;`, "async function tokenFor() { const token = await fetchToken(); return callStore.isActive(id) ? token : null; }"),
    startsRoom("a callback stops a timer and throws", `    const stop = () => {};
    await retry(() => { if (${STALE}) { stop(); throw new Error("stale"); } return fetchToken(); });`),
    { name: "a database client is kept for the whole process", filename: "src/database.ts", code: `const state = { client: null };
export async function database() {
  if (state.client === null) state.client = await createClient();
  return state.client.db();
}
export async function shutdown() { await state.client?.disconnect(); state.client = null; }` },
    { name: "a cache client is kept in a class field", filename: "src/cache.ts", code: `import { createRedis } from "./redis";
export class Cache {
  #client = null;
  async start() { const client = await createRedis(); this.#client = client; }
  async stop() { await this.#client?.disconnect(); this.#client = null; }
}` },
    { name: "a loaded record is only an argument of the disconnect", filename: "src/session.ts", code: `import { loadUser } from "./user";
export class Session {
  user = null;
  async load() { this.user = await loadUser(); }
  leave() { this.transport?.disconnect(this.user.id); }
}` },
    connecting("a late room is closed by the imported helper", `${ATTEMPT}
${OPENED}
    if (${STALE}) { await disconnectRoom(room); return; }
    roomRef.current = room;`),
    connecting("a late room is closed after the store", `${ATTEMPT}
${OPENED}
    roomRef.current = room;
    if (${STALE}) room.disconnect();`),
    connecting("the helper is given the abort signal", `    roomRef.current = await connectToRoom(name, { signal: session.signal });`),
    connecting("the helper is given a function that tells whether the call is still wanted", `${ATTEMPT}
    roomRef.current = await connectToRoom(name, { stale: () => ${STALE} });`),
    connecting("the helper in the same file returns nothing for a late room", `${ATTEMPT}
    const room = await open(attemptRef, attempt);
    if (room === null) return;
    roomRef.current = room;`, { helpers: `async function open(ref, attempt) {
  const room = await connectToRoom();
  if (ref.current === attempt) return room;
  await room.disconnect();
  return null;
}` }),
    connecting("the awaited value only configures what is stored", `    const ticket = await requestCall(name);
    roomRef.current = openRoom(ticket);`),
    { name: "the slot holds an id, and something else is disconnected", filename: "src/use-call.ts", code: `import { useEffect, useRef } from "react";
export function useCall(client) {
  const idRef = useRef(null);
  useEffect(() => () => { if (idRef.current !== null) client.disconnect(); }, [client]);
  return async () => { idRef.current = await client.register(); };
}` },
    { name: "nothing is disconnected", filename: "src/use-report.ts", code: `import { useEffect, useRef } from "react";
export function useReport(load) {
  const reportRef = useRef(null);
  useEffect(() => () => { reportRef.current = null; }, []);
  return async () => { reportRef.current = await load(); };
}` },
  ],
  invalid: [
    late("the room is stored at once", `    roomRef.current = await connectToRoom(name);`),
    late("the room is stored through a variable", `${OPENED}
    roomRef.current = room;`),
    late("the room is a property of the answer, whose refusal is tested", `    const opened = await connectToRoom(name);
    if (opened.kind === "refused") return;
    roomRef.current = opened.room;`),
    late("a listener that reads a ref does not stop the start", `    const room = await connectToRoom(name, { onEnded: () => { if (attemptRef.current === 0) return; report(); } });
    roomRef.current = room;`),
    late("the helper is in the same file", `    roomRef.current = await open(name);`, {
      imports: 'import { Room } from "livekit-client";',
      helpers: "async function open(ticket) { const room = new Room(); await room.connect(ticket.url, ticket.token); return room; }",
    }),
    { name: "an imported function disconnects the room on unmount", filename: "src/use-call.ts", code: `import { useEffect, useRef } from "react";
import { connectToRoom, disconnectRoom } from "./room";
export function useCall(name) {
  const roomRef = useRef(null);
  useEffect(() => () => { void disconnectRoom(roomRef.current); }, []);
  return async () => { roomRef.current = await connectToRoom(name); };
}`, errors: [resourceError("connection", "roomRef")] },
  ],
});
