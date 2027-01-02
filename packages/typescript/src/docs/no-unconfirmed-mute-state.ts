/** @fileoverview no-unconfirmed-mute-state — the documentation and executable examples of `@sarj/no-unconfirmed-mute-state`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_UNCONFIRMED_MUTE_STATE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Change a mute button only after LiveKit has changed the microphone",
  rationale:
    "`setMicrophoneEnabled(true)` rejects when the browser refuses the microphone, for example because the permission was taken back while the call was muted. A button that changed already says \"on\" while nobody hears the caller. The other way round is worse: before the call starts to publish the microphone, `setMicrophoneEnabled(false)` changes nothing and resolves to `undefined`. When the call then turns the microphone on, the button says \"muted\" while the caller is heard.",
  remediation:
    "Show what LiveKit says instead of a copy. In a component below `LiveKitRoom`, read `isMicrophoneEnabled` from `useLocalParticipant()`. Elsewhere set the state from `localParticipant.isMicrophoneEnabled` after the call, also when it failed, and again on `LocalTrackPublished`, `LocalTrackUnpublished`, `TrackMuted` and `TrackUnmuted`. Waiting for the call alone is not enough if the button works before the microphone is published: disable it until then, or mute again after publishing.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Reports `setMicrophoneEnabled`, `setCameraEnabled` and `setScreenShareEnabled` on something named `localParticipant`, when their argument is a variable or its negation.",
    "The reported statement is a plain `set...(value)` or `dispatch(value)` with the same variable: alone, in a flat object or in an updater function without a block body. The name of the setter or of the property must be about the device, such as `muted` or `micOn`. A name such as `setPendingMute` is reported too. Methods such as `player.setMuted(next)`, assignments, action creators and updates inside an `if` are not reported.",
    "It stands before the awaited call, or anywhere beside a call that nobody waits for or whose failure is only logged. A promise that is returned, stored, or passed on together with a function is not followed. A helper that gets only the promise, such as `fireAndForget(promise, \"mute\")`, counts as one that logs.",
    "A `catch` or `finally` that does anything but log counts as handling the failure. So does later code in the same function that mentions `isMicrophoneEnabled`, even if a failure skips it, and a setter from `useOptimistic`. A failure that only the caller of the function handles is reported.",
    "State that is set after the awaited call is not reported, although it is wrong when the call had not published the microphone yet.",
    "Tests, stories and generated files are skipped.",
  ],
  references: [
    "https://docs.livekit.io/reference/client-sdk-js/classes/LocalParticipant.html#setmicrophoneenabled",
    "https://docs.livekit.io/reference/components/react/hook/uselocalparticipant/",
  ],
  examples: [
    {
      id: "rejects-button-before-answer",
      scenarioId: "mute-button",
      title: "The button changes although the microphone may not",
      outcome: "match",
      files: [{
        path: "use-mute.ts",
        source: `import type { Room } from "livekit-client";
import { useState } from "react";

export function useMute(room: Room) {
  const [muted, setMuted] = useState(false);
  const toggle = async () => {
    const next = !muted;
    setMuted(next);
    await room.localParticipant.setMicrophoneEnabled(!next);
  };
  return { muted, toggle };
}
`,
      }],
      focusPath: "use-mute.ts",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-state-of-microphone",
      scenarioId: "mute-button",
      title: "The button shows what the microphone does",
      outcome: "no-match",
      files: [{
        path: "use-mute.ts",
        source: `import { useLocalParticipant } from "@livekit/components-react";

export function useMute() {
  const { isMicrophoneEnabled, localParticipant } = useLocalParticipant();
  const toggle = async () => {
    await localParticipant.setMicrophoneEnabled(!isMicrophoneEnabled);
  };
  return { muted: !isMicrophoneEnabled, toggle };
}
`,
      }],
      focusPath: "use-mute.ts",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
