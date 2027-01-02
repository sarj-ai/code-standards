/** @fileoverview no-missed-agent-departure — the documentation and executable examples of `@sarj/no-missed-agent-departure`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_MISSED_AGENT_DEPARTURE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "End a LiveKit voice call when the agent is gone, not only when the room closes",
  rationale:
    "LiveKit sends `Disconnected` when the user's own connection ends or the room is deleted. An agent that crashes, loses its network or leaves without deleting the room does neither: the room stays open until the last participant leaves, and the page only gets `ParticipantDisconnected`. A page that waits for `Disconnected` keeps showing a running call, with the microphone on and nobody listening.",
  remediation:
    "Listen for `RoomEvent.ParticipantDisconnected` too. Don't hang up at once: LiveKit also sends this event for everybody in the room when the user's own connection is rebuilt, and an agent can be replaced. Wait about three seconds, and disconnect if the room is connected and `remoteParticipants` is still empty. If the room is reconnecting at that moment, wait again. Where others can stay in the room, such as a supervisor, look for the agent instead of an empty room. Use a new `Room` for each call, so that an old timer cannot end the next one. Disconnecting sends `Disconnected`, so the code that ends the call stays in one place.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Reports `.on()`, `.once()` or `.addListener()` with `RoomEvent.Disconnected` or `\"disconnected\"` in a file that names `livekit-client` and turns on a microphone with `setMicrophoneEnabled`, `publishTrack`, `createLocalAudioTrack` or `createLocalTracks`.",
    "The whole file is skipped when it mentions `ParticipantDisconnected` or `numParticipants`, asks whether `remoteParticipants` is empty or still has somebody, or has a `TrackUnsubscribed` or `TrackUnpublished` listener whose code does not say `detach`. What those do is not checked.",
    "Files that mention a `@livekit/components-` package are skipped, because there a hook such as `useVoiceAssistant` often follows the agent. Whether one really does is not checked. A page that shows the agent's state from another file is still reported.",
    "A listener that is also registered for `Reconnected` is not reported, because it usually only stops a timer. A shared handler that does end the call is missed.",
    "A listener in another file is not seen. A call between people is reported like one with an agent. An agent that never joins is another problem and needs its own time limit.",
    "Tests, stories and generated files are skipped.",
  ],
  references: [
    "https://docs.livekit.io/intro/basics/rooms-participants-tracks/webhooks-events/",
    "https://docs.livekit.io/agents/server/job/",
  ],
  examples: [
    {
      id: "rejects-room-end-only",
      scenarioId: "agent-crash",
      title: "Only the end of the room ends the call",
      outcome: "match",
      files: [{
        path: "call.ts",
        source: `import { Room, RoomEvent } from "livekit-client";

export async function joinCall(url: string, token: string, onEnd: () => void): Promise<Room> {
  const room = new Room();
  room.on(RoomEvent.Disconnected, onEnd);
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
      focusPath: "call.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-agent-departure",
      scenarioId: "agent-crash",
      title: "The call also ends when nobody else is left",
      outcome: "no-match",
      files: [{
        path: "call.ts",
        source: `import { ConnectionState, Room, RoomEvent } from "livekit-client";

const GRACE_MS = 3000;

function leaveWhenAlone(room: Room): void {
  setTimeout(() => {
    if (room.remoteParticipants.size > 0 || room.state === ConnectionState.Disconnected) return;
    if (room.state === ConnectionState.Connected) void room.disconnect();
    else leaveWhenAlone(room);
  }, GRACE_MS);
}

export async function joinCall(url: string, token: string, onEnd: () => void): Promise<Room> {
  const room = new Room();
  room.on(RoomEvent.Disconnected, onEnd);
  room.on(RoomEvent.ParticipantDisconnected, () => {
    leaveWhenAlone(room);
  });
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
      focusPath: "call.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
