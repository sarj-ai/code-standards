/** @fileoverview no-leaked-livekit-room — the documentation and executable examples of `@sarj/no-leaked-livekit-room`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_LEAKED_LIVEKIT_ROOM_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Disconnect a LiveKit room when a later step of the same function fails",
  rationale:
    "`setMicrophoneEnabled(true)` rejects when the user refuses the microphone. By then the room is connected and the voice agent may be talking. The error leaves the function before it returns or stores the room, so the page shows a failed call while the real one goes on until the page is closed, and no button can end it.",
  remediation:
    "Put the steps after `new Room()` in a `try`. In its `catch`, call `await room.disconnect()` and throw the error again. Or store the room where the hang-up code finds it before you connect.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Only a room from `new Room(...)` of `livekit-client` that is kept in a local variable is followed, also through `await import(\"livekit-client\")`. The function that makes it must also await `connect`.",
    "A step is an awaited call on the room after `connect`, such as `room.startAudio()` or `room.localParticipant.publishTrack(track)`, alone or inside `Promise.all([...])`. Other awaited calls that may fail are not reported, and neither is a step that is passed to another function or whose first argument is `false`.",
    "Any such call counts as one that can fail. The rule doesn't know which methods of the SDK never reject.",
    "The room counts as shared from the line that returns, stores or passes it, or that gives other code its `disconnect`. A function declaration that does so counts from the start. Steps after that line are not reported, even if nobody disconnects the room.",
    "A `catch` or `finally` that mentions the room counts as handling the failure. So does a `catch` that doesn't end the function.",
    "One step is reported for each room.",
  ],
  references: [
    "https://docs.livekit.io/reference/client-sdk-js/classes/Room.html#disconnect",
    "https://docs.livekit.io/reference/client-sdk-js/classes/LocalParticipant.html#setmicrophoneenabled",
  ],
  examples: [
    {
      id: "rejects-failed-microphone",
      scenarioId: "join-call",
      title: "A refused microphone leaves the call running",
      outcome: "match",
      files: [{
        path: "join-call.ts",
        source: `import { Room } from "livekit-client";

export async function joinCall(url: string, token: string): Promise<Room> {
  const room = new Room();
  await room.connect(url, token);
  await room.localParticipant.setMicrophoneEnabled(true);
  return room;
}
`,
      }],
      focusPath: "join-call.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-disconnect-in-catch",
      scenarioId: "join-call",
      title: "A refused microphone ends the call",
      outcome: "no-match",
      files: [{
        path: "join-call.ts",
        source: `import { Room } from "livekit-client";

export async function joinCall(url: string, token: string): Promise<Room> {
  const room = new Room();
  try {
    await room.connect(url, token);
    await room.localParticipant.setMicrophoneEnabled(true);
  } catch (error) {
    await room.disconnect();
    throw error;
  }
  return room;
}
`,
      }],
      focusPath: "join-call.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
