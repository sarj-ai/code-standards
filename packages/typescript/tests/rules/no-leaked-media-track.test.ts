import rule from "../../src/rules/no-leaked-media-track.js";
import { ruleTester } from "./_tester.js";

const IMPORT = 'import { createLocalAudioTrack, createLocalVideoTrack } from "livekit-client";';
const MIC = "const mic = await createLocalAudioTrack();";
const PUBLISH = "await room.localParticipant.publishTrack(mic);";
const WORKLET = 'await audio.audioWorklet.addModule("/capture.js");';
const inFunction = (body: string) => `async function open(room, audio, call) { ${body} }`;

const safe = (name: string, body: string, head = IMPORT) => ({ name, code: `${head}\n${inFunction(body)}`, filename: "src/open.ts" });
const leak = (name: string, body: string, track = "mic", head = IMPORT) => ({
  ...safe(name, body, head),
  errors: [{ messageId: "noLeakedMediaTrack" as const, data: { track } }],
});

ruleTester().run("no-leaked-media-track", rule, {
  valid: [
    safe("stores the track first", `${MIC} call.mic = mic; ${PUBLISH}`),
    safe("stops the track in the catch", `${MIC} try { ${PUBLISH} } catch (error) { mic.stop(); throw error; } return mic;`),
    safe("always stops the track", `${MIC} try { ${PUBLISH} await call.ended; } finally { mic.stop(); }`),
    safe("goes on and decides later", `${MIC} try { ${PUBLISH} } catch { call.failed = true; } if (call.failed) mic.stop(); return mic;`),
    safe("tries again", `${MIC} for (const delay of call.delays) { try { ${PUBLISH} break; } catch { report(delay); } } return mic;`),
    safe("settles the failure on the promise", `${MIC} await room.localParticipant.publishTrack(mic).catch(() => mic.stop());`),
    safe("another function can stop it", `${MIC} call.stop = () => mic.stop(); ${PUBLISH}`),
    safe("clean-up function declared below", `${MIC} ${PUBLISH} return stop; function stop() { mic.stop(); }`),
    safe("gives the track to a helper", `${MIC} await publish(room, mic);`),
    safe("gives the track to another owner before the step", `${MIC} call.keep(mic); ${PUBLISH}`),
    safe("returns at once", `${MIC} return mic;`),
    safe("published track belongs to the room", `${MIC} await room.localParticipant.publishTrack(mic).catch(report); ${WORKLET} return mic;`),
    safe("does not wait for the step", `${MIC} void room.localParticipant.publishTrack(mic); ${WORKLET} return mic;`),
    safe("leaves when nobody waits any more", `${MIC} if (call.stale) { mic.stop(); await room.disconnect(); return; } call.mic = mic; ${PUBLISH}`),
    safe("step before the microphone opens", `await room.connect(call.url); ${MIC} call.mic = mic;`),
    safe("LiveKit opens the microphone", "await room.localParticipant.setMicrophoneEnabled(true);"),
    safe("another step that settles its own failure", `${MIC} await room.startAudio().catch(report); call.mic = mic; ${PUBLISH}`),
    safe("gives the browser track away", `${MIC} call.meter.add(mic.mediaStreamTrack); ${PUBLISH} return mic;`),
    safe("publishes from another function", `${MIC} queue(async () => { ${PUBLISH} }); return mic;`),
    safe("publishes something else", `${MIC} await room.localParticipant.publishTrack(call.music, mic); return mic;`),
    safe("other steps", `${MIC} await sleep(300); await room.startAudio(); return mic;`),
    safe("same name from another package", `${MIC} ${PUBLISH} return mic;`, 'import { createLocalAudioTrack } from "./tracks"; // not livekit-client'),
    { ...safe("test file", `${MIC} ${PUBLISH} return mic;`), filename: "src/open.test.ts" },
  ],
  invalid: [
    leak("stores the track after the step", `${MIC} ${PUBLISH} call.mic = mic;`),
    leak("returns the track after the step", `${MIC} ${PUBLISH} return mic;`),
    leak("with options", `${MIC} await room.localParticipant.publishTrack(mic, { source: "microphone" }); return mic;`),
    leak("camera", `const camera = await createLocalVideoTrack(); await room.localParticipant.publishTrack(camera); return camera;`, "camera"),
    leak("dynamic import", `const lk = await import("livekit-client"); const mic = await lk.createLocalAudioTrack(); ${PUBLISH} return mic;`, "mic", ""),
    leak("stops only when nobody waits any more", `${MIC} if (call.stale) { mic.stop(); return; } ${PUBLISH} call.mic = mic;`),
    leak("catch that forgets the track", `try { ${MIC} ${PUBLISH} call.mic = mic; } catch { await room.disconnect(); call.failed = true; }`),
    leak("catch that forgets the track and returns", `try { ${MIC} ${PUBLISH} call.mic = mic; } catch { return null; } return room;`),
    leak("never stored", `${MIC} ${PUBLISH}`),
    leak("steps together", `${MIC} await Promise.all([room.localParticipant.publishTrack(mic), room.startAudio()]); return mic;`),
    leak("another step first", `${MIC} await room.connect(call.url); ${PUBLISH} return mic;`),
    leak("listener on the track", `${MIC} mic.on("ended", report); ${PUBLISH} call.mic = mic;`),
  ],
});
