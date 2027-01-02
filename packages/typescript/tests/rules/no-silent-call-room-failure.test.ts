import rule from "../../src/rules/no-silent-call-room-failure.js";
import { ruleTester } from "./_tester.js";

const IMPORT = 'import { LiveKitRoom } from "@livekit/components-react";';
const page = (attributes: string, { before = "", imports = IMPORT, tag = "LiveKitRoom" } = {}) =>
  `${imports} export function Call({ call, end, fail, room, ...rest }) { ${before} return <${tag} serverUrl={call.url} token={call.token} ${attributes}><Bar /></${tag}>; }`;

const safe = (name: string, attributes: string, options?: Parameters<typeof page>[1]) => ({ name, code: page(attributes, options), filename: "src/call.tsx" });
const silent = (name: string, attributes: string, device = "microphone", options?: Parameters<typeof page>[1]) => ({
  ...safe(name, attributes, options),
  errors: [{ messageId: "noSilentCallRoomFailure" as const, data: { device } }],
});

ruleTester({ lang: "tsx" }).run("no-silent-call-room-failure", rule, {
  valid: [
    safe("tells the caller", "audio connect onDisconnected={end} onError={fail}"),
    safe("tells the caller about the device", "audio connect onMediaDeviceFailure={fail}"),
    safe("only listens", "connect onDisconnected={end}"),
    safe("microphone off", "audio={false} video={false} connect"),
    safe("attributes that are not visible here", "audio connect {...rest}"),
    safe("attributes that are not visible here, in front", "{...rest} audio connect"),
    safe("the page owns the room", "audio connect room={room}"),
    safe("never connects", "audio connect={false}"),
    safe("simulated room", "audio simulateParticipants={3}"),
    safe("asks for the microphone first", "audio connect", { before: "const ask = () => navigator.mediaDevices.getUserMedia({ audio: true });" }),
    safe("opens the microphone itself", "audio connect", { before: "const ask = () => createLocalAudioTrack();" }),
    safe("looks at the permission first", "audio connect", { before: 'const ask = () => navigator.permissions.query({ name: "microphone" });' }),
    safe("reads the error of the microphone", "audio connect", { before: "const { lastMicrophoneError } = useLocalParticipant();" }),
    safe("listens on the room", "audio connect", { before: "useEvents(RoomEvent.MediaDevicesError, fail);" }),
    safe("a component of the same name", "audio connect", { imports: 'import { LiveKitRoom } from "./room"; import { Bar } from "@livekit/components-react";' }),
    safe("another component", "audio connect", { imports: 'import { VideoConference } from "@livekit/components-react";', tag: "VideoConference" }),
    { name: "a test", code: page("audio connect"), filename: "src/call.test.tsx" },
  ],
  invalid: [
    silent("no handler", "audio connect"),
    silent("only the end of the call", "audio connect video={false} onConnected={start} onDisconnected={end}"),
    silent("connects by default", "audio={true}"),
    silent("connects later", "audio connect={call !== null}"),
    silent("microphone settings", "audio={{ echoCancellation: true }} connect"),
    silent("microphone that may be off", "audio={call.speaks} connect"),
    silent("camera", "audio={false} video connect", "camera"),
    silent("screen share", "screen connect", "screen share"),
    silent("another name", "audio connect", "microphone", { imports: 'import { LiveKitRoom as Room } from "@livekit/components-react";', tag: "Room" }),
    silent("the whole package", "audio connect", "microphone", { imports: 'import * as LiveKit from "@livekit/components-react";', tag: "LiveKit.LiveKitRoom" }),
  ],
});
