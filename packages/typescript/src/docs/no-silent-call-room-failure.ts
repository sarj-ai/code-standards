/** @fileoverview no-silent-call-room-failure — the documentation and executable examples of `@sarj/no-silent-call-room-failure`. */

import type { RuleDocumentation } from "../documentation.js";

export const NO_SILENT_CALL_ROOM_FAILURE_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Tell the caller when a LiveKit room cannot use the microphone",
  rationale:
    "`<LiveKitRoom audio>` asks for the microphone while it joins the room. When the browser refuses it, the room connects anyway: `onConnected` runs, `onDisconnected` does not, and the error goes to the console. The page shows a running call, at best with a muted microphone, and the user speaks to nobody without learning why.",
  remediation:
    "Pass `onError`, which also runs when the microphone could not be published or the connection failed. Say there why the call doesn't work, for example that the browser blocks the microphone, and end the call if it needs the device. Keep the first error: removing the room while it still connects causes a second one, \"Client initiated disconnect\". Give `LiveKitRoom` the same function on every render, with `useCallback` or from outside the component: after a failed connection a new `onError` makes it try again, without end if the handler only stores the error. `onDisconnected` and `onConnected` can run before or after `onError`, so don't let them clear the message.",
  category: "correctness",
  autofix: "none",
  requiresTypeInformation: false,
  limitations: [
    "Reports `LiveKitRoom` from `@livekit/components-react` with `audio`, `video` or `screen`, and without `onError` and `onMediaDeviceFailure`. The hook `useLiveKitRoom` and a `LiveKitRoom` that another module exports again are not checked.",
    "`onMediaDeviceFailure` alone is accepted, although it does not run when publishing or connecting fails. What a handler does is not checked either.",
    "Not reported: an element with a spread after which the handler could be missing or present, one that gets its `room` from the page, one with `connect={false}`, and one with `simulateParticipants`.",
    "A file that mentions `getUserMedia`, `createLocalAudioTrack` and its relatives, `permissions.query`, `MediaDevicesError`, `lastMicrophoneError`, `lastCameraError` or `PreJoin` is skipped, because it can notice the refusal in another way. A component in another file that does so is not seen, and the room is reported. So is a room whose page only shows a muted microphone.",
    "Tests, stories and generated files are skipped.",
  ],
  references: [
    "https://docs.livekit.io/reference/components/react/component/livekitroom/",
    "https://github.com/livekit/components-js/blob/main/packages/react/src/hooks/useLiveKitRoom.ts",
  ],
  examples: [
    {
      id: "rejects-silent-room",
      scenarioId: "refused-microphone",
      title: "Nobody hears of a refused microphone",
      outcome: "match",
      files: [{
        path: "call.tsx",
        source: `import { LiveKitRoom, RoomAudioRenderer } from "@livekit/components-react";

interface CallProps {
  readonly onEnd: () => void;
  readonly serverUrl: string;
  readonly token: string;
}

export function Call({ onEnd, serverUrl, token }: CallProps) {
  return (
    <LiveKitRoom audio onDisconnected={onEnd} serverUrl={serverUrl} token={token}>
      <RoomAudioRenderer />
    </LiveKitRoom>
  );
}
`,
      }],
      focusPath: "call.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "accepts-reported-failure",
      scenarioId: "refused-microphone",
      title: "The page ends the call and says why",
      outcome: "no-match",
      files: [{
        path: "call.tsx",
        source: `import { LiveKitRoom, RoomAudioRenderer } from "@livekit/components-react";
import { useCallback, useState } from "react";

interface CallProps {
  readonly onEnd: () => void;
  readonly serverUrl: string;
  readonly token: string;
}

export function Call({ onEnd, serverUrl, token }: CallProps) {
  const [failure, setFailure] = useState<Error | null>(null);
  const keepFirst = useCallback((error: Error) => {
    setFailure((first) => first ?? error);
  }, []);
  if (failure !== null) return <p role="alert">The call could not start: {failure.message}</p>;
  return (
    <LiveKitRoom audio onDisconnected={onEnd} onError={keepFirst} serverUrl={serverUrl} token={token}>
      <RoomAudioRenderer />
    </LiveKitRoom>
  );
}
`,
      }],
      focusPath: "call.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
