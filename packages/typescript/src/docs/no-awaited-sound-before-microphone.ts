/** @fileoverview no-awaited-sound-before-microphone — the documentation and executable examples of `@sarj/no-awaited-sound-before-microphone`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_AWAITED_SOUND_BEFORE_MICROPHONE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Open the microphone before waiting for a LiveKit room's sound",
  rationale:
    "On an iPhone, `room.startAudio()` also plays a silent element that LiveKit feeds from an `AudioContext`. When the browser keeps that context suspended, the promise neither resolves nor rejects. A page that waits for it before it opens the microphone stays on \"connecting\" and the agent hears nothing. Once the page records, WebKit lets it play the audio of a call without another tap.",
  remediation:
    "Open the microphone first, then call `room.startAudio()` without `await` and handle its failure. Show a sound button while `room.canPlaybackAudio` is false; `RoomEvent.AudioPlaybackStatusChanged` says when that changes. `setMicrophoneEnabled` also starts the sound by itself, `createLocalAudioTrack` does not. A `catch` around the wait is not enough, because a promise that stays pending never reaches it. If you start the sound first because the microphone prompt could use up the tap, call `startAudio()` in the tap handler before its first `await`, even before `connect`, and don't wait for it.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Reports an awaited `.startAudio()` when the same function opens the microphone later with `setMicrophoneEnabled`, `createLocalAudioTrack`, `createLocalTracks`, `enableCameraAndMicrophone` or `getUserMedia({ audio })`. The file must name `livekit-client`. The receiver's type is not checked.",
    "Follows one function of the same file on each side, such as `await play(room); await speak(room);`. Longer chains, other files and functions wrapped in `useCallback` are not followed.",
    "A wait inside `Promise.race` or passed to another function is taken as limited in time. A promise that is stored first and awaited later is missed.",
    "A microphone that another function has already opened is not seen, so such a call is still reported.",
    "A function that opens the microphone earlier is not reported, unless it calls `.stop()` before the sound. `warm ?? (await createLocalAudioTrack())` is not reported either, because the microphone is usually open then.",
    "`publishTrack` does not count as opening a microphone. Waiting for the sound between opening and publishing a track can still delay a call and is not reported.",
    "Tests, stories and generated files are skipped.",
  ],
  references: [
    "https://docs.livekit.io/transport/media/subscribe/",
    "https://webkit.org/blog/7763/a-closer-look-into-webrtc/",
  ],
  examples: [
    {
      id: "rejects-sound-first",
      scenarioId: "join-call",
      title: "The microphone waits for the sound",
      outcome: "match",
      files: [{
        path: "call.ts",
        source: `import type { Room } from "livekit-client";

export async function joinCall(room: Room, url: string, token: string, showSoundButton: () => void): Promise<void> {
  await room.connect(url, token);
  await room.startAudio().catch(showSoundButton);
  await room.localParticipant.setMicrophoneEnabled(true);
}
`,
      }],
      focusPath: "call.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-microphone-first",
      scenarioId: "join-call",
      title: "The microphone opens first and nothing waits for the sound",
      outcome: "no-match",
      files: [{
        path: "call.ts",
        source: `import { type Room, RoomEvent } from "livekit-client";

export async function joinCall(room: Room, url: string, token: string, showSoundButton: (isShown: boolean) => void): Promise<void> {
  const update = (): void => {
    showSoundButton(!room.canPlaybackAudio);
  };
  room.on(RoomEvent.AudioPlaybackStatusChanged, update);
  await room.connect(url, token);
  await room.localParticipant.setMicrophoneEnabled(true);
  update();
  room.startAudio().catch(update);
}
`,
      }],
      focusPath: "call.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
