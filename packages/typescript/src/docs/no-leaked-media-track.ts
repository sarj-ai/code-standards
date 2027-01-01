/** @fileoverview no-leaked-media-track — the documentation and executable examples of `@sarj/no-leaked-media-track`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_LEAKED_MEDIA_TRACK_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Stop a microphone or camera track when publishing it fails",
  rationale:
    "`publishTrack(track)` rejects when the call ends while it is publishing, or when the token may not publish. In both cases LiveKit leaves a track that the page made itself running, and `room.disconnect()` only stops tracks that were published. The error leaves the function before the track is stored, so the page shows a failed call while the browser still records, and no button can stop it. `setMicrophoneEnabled(true)` doesn't have this problem: it stops its own track.",
  remediation:
    "Store the track where the clean-up code finds it, such as a ref, before you await `publishTrack`. Or put the step in a `try`, and in its `catch` call `track.stop()` and throw the error again.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Only a local variable whose initial value is `await createLocalAudioTrack(...)` or `await createLocalVideoTrack(...)` of `livekit-client` is followed. Tracks from `createLocalTracks` or `getUserMedia` are not.",
    "The reported step is an awaited `publishTrack(track)` in the same function, alone or inside `Promise.all([...])`. Other steps that fail before the track is stored are not reported.",
    "The track counts as shared from the line that returns, stores or passes it, or that reads its `mediaStreamTrack`. Steps after that line are not reported, even if nobody stops the track.",
    "A `catch` or `finally` that mentions the track counts as handling the failure. So does a `catch` that goes on to code that mentions it.",
    "One step is reported for each track.",
  ],
  references: [
    "https://docs.livekit.io/reference/client-sdk-js/classes/LocalParticipant.html#publishtrack",
    "https://developer.mozilla.org/en-US/docs/Web/API/MediaStreamTrack/stop",
  ],
  examples: [
    {
      id: "rejects-track-stored-after-publish",
      scenarioId: "publish-microphone",
      title: "A failed publish leaves the microphone on",
      outcome: "match",
      files: [{
        path: "publish-microphone.ts",
        source: `import { createLocalAudioTrack, type LocalAudioTrack, type Room } from "livekit-client";

export async function publishMicrophone(room: Room, call: { microphone?: LocalAudioTrack }): Promise<void> {
  const track = await createLocalAudioTrack();
  await room.localParticipant.publishTrack(track);
  call.microphone = track;
}
`,
      }],
      focusPath: "publish-microphone.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-track-stored-before-publish",
      scenarioId: "publish-microphone",
      title: "The hang-up code can stop the microphone",
      outcome: "no-match",
      files: [{
        path: "publish-microphone.ts",
        source: `import { createLocalAudioTrack, type LocalAudioTrack, type Room } from "livekit-client";

export async function publishMicrophone(room: Room, call: { microphone?: LocalAudioTrack }): Promise<void> {
  const track = await createLocalAudioTrack();
  call.microphone = track;
  await room.localParticipant.publishTrack(track);
}
`,
      }],
      focusPath: "publish-microphone.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
