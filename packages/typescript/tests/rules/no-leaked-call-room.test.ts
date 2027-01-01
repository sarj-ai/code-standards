import rule from "../../src/rules/no-leaked-call-room.js";
import { ruleTester } from "./_tester.js";

const IMPORT = 'import { Room } from "livekit-client";';
const CONNECT = "await room.connect(url, token);";
const MICROPHONE = "await room.localParticipant.setMicrophoneEnabled(true);";
const inFunction = (body: string) => `async function join(url, token, calls) { ${body} }`;

const safe = (name: string, body: string, head = IMPORT) => ({ name, code: `${head}\n${inFunction(body)}`, filename: "src/join.ts" });
const leak = (name: string, body: string, head = IMPORT, room = "room") => ({
  ...safe(name, body, head),
  errors: [{ messageId: "noLeakedCallRoom" as const, data: { room } }],
});

ruleTester().run("no-leaked-call-room", rule, {
  valid: [
    safe("disconnects and throws again", `const room = new Room(); try { ${CONNECT} ${MICROPHONE} } catch (error) { await room.disconnect(); throw error; } return room;`),
    safe("catch gives the room to a helper", `const room = new Room(); ${CONNECT} try { ${MICROPHONE} } catch { hangUp(room); return null; } return room;`),
    safe("finally always disconnects", `const room = new Room(); try { ${CONNECT} ${MICROPHONE} } finally { await room.disconnect(); }`),
    safe("outer catch disconnects", `const room = new Room(); try { ${CONNECT} try { ${MICROPHONE} } catch (error) { throw new Error("microphone", { cause: error }); } } catch { await room.disconnect(); return null; } return room;`),
    safe("goes on without a microphone", `const room = new Room(); ${CONNECT} try { ${MICROPHONE} } catch { calls.muted = true; } return room;`),
    safe("settles the failure on the promise", `const room = new Room(); ${CONNECT} await room.localParticipant.setMicrophoneEnabled(true).catch(report); return room;`),
    safe("handles the failure in then", `const room = new Room(); ${CONNECT} await room.localParticipant.setMicrophoneEnabled(true).then(show, report); return room;`),
    safe("settles all failures", `const room = new Room(); ${CONNECT} await Promise.allSettled([room.startAudio(), room.localParticipant.setMicrophoneEnabled(true)]); return room;`),
    safe("stores the room before it connects", `const room = new Room(); calls.current = room; ${CONNECT} ${MICROPHONE}`),
    safe("stores the room after the last listener", `const room = new Room(); calls.current = room.on("disconnected", stop); ${CONNECT} ${MICROPHONE}`),
    safe("stores the room between the two steps", `const room = new Room(); ${CONNECT} calls.set(url, room); ${MICROPHONE}`),
    safe("another function can hang up", `const room = new Room(); calls.hangUp = () => room.disconnect(); ${CONNECT} ${MICROPHONE}`),
    safe("gives its disconnect to a signal", `const room = new Room(); calls.signal.addEventListener("abort", room.disconnect); ${CONNECT} ${MICROPHONE}`),
    safe("passes the room to the step", `const room = new Room(); ${CONNECT} await publish(room, room.localParticipant);`),
    safe("returns as soon as it is connected", `const room = new Room(); ${CONNECT} return room;`),
    safe("does not wait for the step", `const room = new Room(); ${CONNECT} void room.localParticipant.setMicrophoneEnabled(true); return room;`),
    safe("only disconnects afterwards", `const room = new Room(); ${CONNECT} await room.disconnect();`),
    safe("disconnected before the step", `const room = new Room(); ${CONNECT} if (calls.stopped) { await room.disconnect(); await room.localParticipant.setAttributes({}); return null; } return room;`),
    safe("reads a property for another call", `const room = new Room(); ${CONNECT} await calls.save(room.name); await sleep(room.numParticipants); return room;`),
    safe("connects to a second server", `const room = new Room(); try { ${CONNECT} } catch { await room.connect(calls.backup, token); } return room;`),
    safe("clean-up function declared below", `const room = new Room(); try { ${CONNECT} ${MICROPHONE} } catch (error) { await hangUp(); throw error; } return { hangUp }; async function hangUp() { await room.disconnect(); }`),
    safe("tries the step again", `const room = new Room(); ${CONNECT} for (const delay of calls.delays) { try { ${MICROPHONE} break; } catch { await sleep(delay); continue; } } return room;`),
    safe("wrapper that returns the error", `const room = new Room(); ${CONNECT} const { error } = await settle(room.localParticipant.setMicrophoneEnabled(true)); if (error) await room.disconnect(); return room;`),
    safe("keeps the microphone off", `const room = new Room(); ${CONNECT} await room.localParticipant.setMicrophoneEnabled(false); return room;`),
    safe("never connects", `const room = new Room(); ${MICROPHONE} return room;`),
    safe("room that a caller made", `const room = calls.room; ${CONNECT} ${MICROPHONE} return room;`),
    safe("Room of another package", `const room = new Room(); ${CONNECT} ${MICROPHONE} return room;`, 'import { Room } from "hotel"; // not livekit-client'),
    { ...safe("test file", `const room = new Room(); ${CONNECT} ${MICROPHONE} return room;`), filename: "src/join.test.ts" },
  ],
  invalid: [
    leak("microphone", `const room = new Room(); ${CONNECT} ${MICROPHONE} return room;`),
    leak("blocked sound", `const room = new Room(); ${CONNECT} await room.startAudio(); calls.current = room;`),
    leak("room from a dynamic import, cast to another type", `const lk = await import("livekit-client"); const call = new lk.Room({ dynacast: true }) as unknown as Call; await call.connect(url, token); await call.localParticipant.setMicrophoneEnabled(true); return call;`, "", "call"),
    leak("destructured dynamic import", `const { Room } = await import("livekit-client"); const room = new Room(); ${CONNECT} ${MICROPHONE} return room;`, ""),
    leak("namespace import", `const room = new LiveKit.Room(); ${CONNECT} ${MICROPHONE} return room;`, 'import * as LiveKit from "livekit-client";'),
    leak("room inside the returned object", `const room = new Room(); ${CONNECT} ${MICROPHONE} return { kind: "room", room };`),
    leak("listeners don't share the room", `const room = new Room(); room.on("a", stop).on("b", () => show(room.localParticipant.identity)); ${CONNECT} ${MICROPHONE} return room;`),
    leak("catch that forgets the room", `const room = new Room(); try { ${CONNECT} ${MICROPHONE} } catch (error) { report(error); return null; } return room;`),
    leak("catch after which nothing mentions the room", `try { const room = new Room(); ${CONNECT} ${MICROPHONE} calls.current = room; } catch { calls.failed = true; } return calls;`),
    leak("finally that forgets the room", `const room = new Room(); try { ${CONNECT} ${MICROPHONE} } finally { calls.busy = false; } return room;`),
    leak("disconnects only when all went well", `const room = new Room(); ${CONNECT} ${MICROPHONE} await room.disconnect();`),
    leak("disconnects only in an earlier branch", `const room = new Room(); ${CONNECT} if (calls.stopped) { await room.disconnect(); return null; } ${MICROPHONE} return room;`),
    leak("steps together", `const room = new Room(); ${CONNECT} await Promise.all([room.startAudio(), ready()]); return room;`),
    leak("step inside a condition", `const room = new Room(); ${CONNECT} if (calls.voice) ${MICROPHONE} return room;`),
    leak("step inside the catch", `const room = new Room(); ${CONNECT} try { await ready(); } catch { ${MICROPHONE} } return room;`),
    leak("one report for two steps", `const room = new Room(); ${CONNECT} ${MICROPHONE} await room.startAudio(); return room;`),
  ],
});
