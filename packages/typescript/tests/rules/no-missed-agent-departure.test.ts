import rule from "../../src/rules/no-missed-agent-departure.js";
import { ruleTester } from "./_tester.js";

const IMPORT = 'import { Room, RoomEvent } from "livekit-client";';
const ENDS = "room.on(RoomEvent.Disconnected, end);";
const SPEAKS = "await room.localParticipant.setMicrophoneEnabled(true);";
const call = (body: string, { imports = IMPORT, speaks = SPEAKS } = {}) =>
  `${imports} export async function join(room, end, { url, token }) { ${body} await room.connect(url, token); ${speaks} }`;

const safe = (name: string, body: string, options?: Parameters<typeof call>[1]) => ({ name, code: call(body, options), filename: "src/call.ts" });
const missed = (name: string, body: string, options?: Parameters<typeof call>[1]) => ({
  ...safe(name, body, options),
  errors: [{ messageId: "noMissedAgentDeparture" as const }],
});

ruleTester({ lang: "ts" }).run("no-missed-agent-departure", rule, {
  valid: [
    safe("hears the agent leave", `${ENDS} room.on(RoomEvent.ParticipantDisconnected, leaveWhenAlone);`),
    safe("hears the agent leave, by name", 'room.on("disconnected", end); room.on("participantDisconnected", leaveWhenAlone);'),
    safe("looks whether anybody is left", `${ENDS} setInterval(() => { if (room.remoteParticipants.size === 0) end(); }, 1000);`),
    safe("looks whether anybody is left, by truth", `${ENDS} setInterval(() => { if (!call.room.remoteParticipants.size) end(); }, 1000);`),
    safe("looks for the agent", `${ENDS} setInterval(() => { if (!room.remoteParticipants.has(agent)) end(); }, 1000);`),
    safe("counts the participants", `${ENDS} setInterval(() => { if (room.numParticipants < 2) end(); }, 1000);`),
    safe("ends with the agent's voice", `${ENDS} room.on(RoomEvent.TrackUnsubscribed, () => { end(); });`),
    safe("ends with the agent's voice, by name", `${ENDS} room.on("trackUnpublished", end);`),
    safe("only stops a timer", "room.on(RoomEvent.Reconnected, stopTimer); room.on(RoomEvent.Disconnected, stopTimer);"),
    safe("no end of the call at all", ""),
    safe("another event", "room.on(RoomEvent.Connected, end);"),
    safe("another list of events", "room.on(SocketEvent.Disconnected, end);"),
    safe("takes the listener off", "room.off(RoomEvent.Disconnected, end);"),
    safe("only listens", ENDS, { speaks: "" }),
    safe("a page built with LiveKit components", ENDS, { imports: `${IMPORT} import { RoomContext } from "@livekit/components-react";` }),
    safe("not LiveKit", 'room.on("disconnected", end);', { imports: 'import { Room } from "./room";' }),
    { name: "a test", code: call(ENDS), filename: "src/call.test.ts" },
  ],
  invalid: [
    missed("only the end of the room", ENDS),
    missed("once", "room.once(RoomEvent.Disconnected, end);"),
    missed("by name", 'room.on("disconnected", end);'),
    missed("SDK loaded on demand", "const kit = await import('livekit-client'); room.on(kit.RoomEvent.Disconnected, end);", { imports: "" }),
    missed("its own track", ENDS, { speaks: "await room.localParticipant.publishTrack(await createLocalAudioTrack());" }),
    missed("the agent's voice is only detached", `${ENDS} room.on(RoomEvent.TrackUnsubscribed, (track) => { for (const element of track.detach()) element.remove(); });`),
    missed("the page detaches the agent's voice", `${ENDS} room.on(RoomEvent.TrackUnsubscribed, (track) => { handlers.onDetach(track); });`),
    missed("asks only whether the agent has come", `${ENDS} if (room.remoteParticipants.size > 0) start();`),
    missed("ends the call beside a timer", `room.on(RoomEvent.Reconnected, stopTimer); room.on(RoomEvent.Disconnected, stopTimer); ${ENDS}`),
    missed("follows what the agent does", `${ENDS} room.on(RoomEvent.ParticipantAttributesChanged, show);`),
  ],
});
