import rule from "../../src/rules/no-awaited-sound-before-microphone.js";
import { ruleTester } from "./_tester.js";

const IMPORT = 'import { createLocalAudioTrack, Room } from "livekit-client";';
const SPEAKS = "await room.localParticipant.setMicrophoneEnabled(true);";
const file = (code: string, imports = IMPORT) => `${imports} ${code}`;
const call = (body: string) => file(`export async function join(room: Room) { ${body} }`);

const safe = (name: string, code: string) => ({ name, code, filename: "src/call.ts" });
const late = (name: string, code: string) => ({ ...safe(name, code), errors: [{ messageId: "noAwaitedSoundBeforeMicrophone" as const }] });

ruleTester({ lang: "ts" }).run("no-awaited-sound-before-microphone", rule, {
  valid: [
    safe("microphone first", call(`${SPEAKS} await room.startAudio();`)),
    safe("does not wait", call(`room.startAudio().catch(showButton); ${SPEAKS}`)),
    safe("void", call(`void room.startAudio(); ${SPEAKS}`)),
    safe("waits for a limited time", call(`await Promise.race([room.startAudio(), sleep(1000)]); ${SPEAKS}`)),
    safe("a helper that limits the wait", call(`await within(room.startAudio(), 1000); ${SPEAKS}`)),
    safe("both at once", call("await Promise.all([room.startAudio(), room.localParticipant.setMicrophoneEnabled(true)]); await room.localParticipant.setMicrophoneEnabled(true);")),
    safe("publishes an open microphone", call("const mic = await createLocalAudioTrack(); await room.startAudio(); await room.localParticipant.publishTrack(mic);")),
    safe("only the sound button", call("await room.startAudio();")),
    safe("turns the microphone off", call("await room.startAudio(); await room.localParticipant.setMicrophoneEnabled(false);")),
    safe("opens only the camera", call("await room.startAudio(); await navigator.mediaDevices.getUserMedia({ audio: false, video: true });")),
    safe("opens only the camera with LiveKit", call("await room.startAudio(); await createLocalTracks({ audio: false, video: true });")),
    safe("a microphone opened in advance", call("await room.startAudio(); const mic = warm ?? (await createLocalAudioTrack()); await room.localParticipant.publishTrack(mic);")),
    safe("a callback that opens nothing", file("export async function join(room: Room, done: () => void) { if (isListening) { await room.startAudio(); done(); return; } await createLocalAudioTrack(); }")),
    safe("the other branch", call(`if (isListening) { await room.startAudio(); } else { ${SPEAKS} }`)),
    safe("a branch that ends", call(`if (isListening) { await room.startAudio(); return; } ${SPEAKS}`)),
    safe("another handler", file("export const sound = async () => { await room.startAudio(); }; export const mic = async () => { await room.localParticipant.setMicrophoneEnabled(true); };")),
    safe("a helper nobody waits for", file(`async function play(room: Room) { await room.startAudio(); } export async function join(room: Room) { void play(room); ${SPEAKS} }`)),
    safe("a helper after the microphone", file(`async function play(room: Room) { await room.startAudio(); } export async function join(room: Room) { ${SPEAKS} await play(room); }`)),
    safe("not LiveKit", file(`export async function join(room: Room) { await room.startAudio(); ${SPEAKS} }`, 'import { Room } from "./room";')),
    { name: "a test", code: call(`await room.startAudio(); ${SPEAKS}`), filename: "src/call.test.ts" },
  ],
  invalid: [
    late("waits for the sound", call(`await room.startAudio(); ${SPEAKS}`)),
    late("catches the refusal only", call(`await room.startAudio().catch(showButton); ${SPEAKS}`)),
    late("reads the outcome", call(`const isOn = await room.startAudio().then(() => true).catch(() => false); ${SPEAKS}`)),
    late("inside try", call(`try { await room.startAudio(); } catch { showButton(); } ${SPEAKS}`)),
    late("under a condition", call(`if (!room.canPlaybackAudio) await room.startAudio(); ${SPEAKS}`)),
    late("an optional room", call(`await ref.current?.startAudio(); ${SPEAKS}`)),
    late("with other sounds", call(`await Promise.all([tone.play(), room.startAudio()]).catch(log); ${SPEAKS}`)),
    late("creates a track", call("await room.startAudio(); const mic = await createLocalAudioTrack(); await room.localParticipant.publishTrack(mic);")),
    late("asks the browser", call("await room.startAudio(); await navigator.mediaDevices.getUserMedia({ audio: true });")),
    late("the microphone is the user's choice", call("await room.startAudio(); await room.localParticipant.setMicrophoneEnabled(!isMuted);")),
    late("both devices", call("await room.startAudio(); await createLocalTracks({ video: true });")),
    late("only asked for permission before", call(`const probe = await navigator.mediaDevices.getUserMedia({ audio: true }); for (const track of probe.getTracks()) track.stop(); await room.startAudio(); ${SPEAKS}`)),
    late("a callback before the sound", file("export async function join(room: Room, show: () => void) { show(); await room.startAudio(); await createLocalAudioTrack(); }")),
    late("SDK loaded on demand", file(`export async function join() { const { Room } = await import("livekit-client"); const room = new Room(); await room.startAudio(); ${SPEAKS} }`, "")),
    late("a helper plays", file(`async function play(room: Room) { try { await room.startAudio(); return true; } catch { return false; } } export async function join(room: Room) { show(await play(room)); ${SPEAKS} }`)),
    late("a helper returns the promise", file(`const play = (room: Room) => room.startAudio(); export async function join(room: Room) { await play(room); ${SPEAKS} }`)),
    late("a helper opens the microphone", file("async function speak(room: Room) { await room.localParticipant.setMicrophoneEnabled(true); } export async function join(room: Room) { await room.startAudio(); await speak(room); }")),
    late("two helpers", file("async function play(room: Room) { await room.startAudio(); } async function speak() { return createLocalAudioTrack(); } export async function join(room: Room) { await play(room); return speak(); }")),
  ],
});
