import rule from "../../src/rules/no-unconfirmed-mute-state.js";
import { ruleTester } from "./_tester.js";

const STATE = "const [muted, setMuted] = useState(false);";
const NEXT = "const next = !muted;";
const SWITCH = "room.localParticipant.setMicrophoneEnabled(!next)";
const inHook = (body: string) => `function useCall(room) { ${STATE} const toggle = async () => { ${body} }; return toggle; }`;

const safe = (name: string, body: string) => ({ name, code: inHook(body), filename: "src/use-call.ts" });
const early = (name: string, body: string, data = { actual: "isMicrophoneEnabled", device: "microphone", method: "setMicrophoneEnabled" }) => ({
  ...safe(name, body),
  errors: [{ messageId: "noUnconfirmedMuteState" as const, data }],
});

ruleTester().run("no-unconfirmed-mute-state", rule, {
  valid: [
    safe("waits for the answer", `${NEXT} await ${SWITCH}; setMuted(next);`),
    safe("shows what the microphone does", `try { await room.localParticipant.setMicrophoneEnabled(muted); } catch (error) { console.error(error); } finally { setMuted(!room.localParticipant.isMicrophoneEnabled); }`),
    safe("puts the button back in the catch", `${NEXT} setMuted(next); try { await ${SWITCH}; } catch { setMuted(!next); }`),
    safe("puts the button back in the finally", `${NEXT} setMuted(next); try { await ${SWITCH}; } finally { setMuted(!room.localParticipant.isMicrophoneEnabled); }`),
    safe("puts the button back on the promise", `${NEXT} setMuted(next); ${SWITCH}.catch(() => setMuted(!next));`),
    safe("puts the button back after logging", `${NEXT} setMuted(next); ${SWITCH}.catch((error) => { console.error(error); setMuted(!next); });`),
    safe("named handler of this file that puts it back", `${NEXT} const undo = () => { setMuted(!next); }; setMuted(next); ${SWITCH}.catch(undo);`),
    safe("imported handler that may put it back", `${NEXT} setMuted(next); ${SWITCH}.catch(restore);`),
    safe("tells the user", `${NEXT} setMuted(next); ${SWITCH}.catch(() => { toast.error("The microphone is blocked"); });`),
    safe("always reads the microphone", `${NEXT} setMuted(next); ${SWITCH}.finally(sync);`),
    safe("changes the button when it worked", `${NEXT} ${SWITCH}.then(() => setMuted(next)).catch(report);`),
    safe("helper that can put it back", `${NEXT} setMuted(next); run(${SWITCH}, () => setMuted(!next));`),
    safe("gives the promise to the caller", `${NEXT} setMuted(next); return ${SWITCH};`),
    safe("keeps the promise", `${NEXT} setMuted(next); const answer = ${SWITCH}; await settle(answer);`),
    safe("state that says it is not done", `${NEXT} setBusy(true); await ${SWITCH}; setMuted(next);`),
    safe("another value", `${NEXT} setVolume(level); await ${SWITCH}; setMuted(next);`),
    safe("remembers that the user was asked", `${NEXT} setAsked({ at: now, by: "button" }); await ${SWITCH}; setMuted(next);`),
    safe("not a state update", `${NEXT} settle(next); track("mute", { next }); await ${SWITCH}; setMuted(next);`),
    safe("always off", `setMuted(true); await room.localParticipant.setMicrophoneEnabled(false);`),
    safe("reads the state of the SDK", `await room.localParticipant.setMicrophoneEnabled(!room.localParticipant.isMicrophoneEnabled);`),
    safe("another object", `${NEXT} setMuted(next); await recorder.setMicrophoneEnabled(!next);`),
    safe("updater of another state", `${NEXT} setTaps((count) => count + 1); await ${SWITCH}; setMuted(next);`),
    safe("reads the microphone after a logged failure", `${NEXT} setMuted(next); try { await ${SWITCH}; } catch (error) { console.error(error); } setMuted(!room.localParticipant.isMicrophoneEnabled);`),
    safe("reads the microphone after a dropped failure", `${NEXT} setMuted(next); await ${SWITCH}.catch(console.error); setMuted(!room.localParticipant.isMicrophoneEnabled);`),
    safe("shows what was asked for", `${NEXT} setRequested(next); setStatus({ busy: true, target: next }); await ${SWITCH}; setMuted(next);`),
    safe("stores a preference", `${NEXT} storage.setItem("muted", next); setCookie("muted", next); updateAnalytics({ muted: next }); await ${SWITCH}; setMuted(next);`),
    safe("another player", `${NEXT} player.setMuted(next); await ${SWITCH}; setMuted(next);`),
    safe("another device", `${NEXT} await room.localParticipant.setCameraEnabled(next); setCameraOn(next); await ${SWITCH}; setMuted(next);`),
    safe("handler that logs and puts it back", `${NEXT} setMuted(next); ${SWITCH}.catch(reportAndRevert);`),
    safe("handler that tells the user", `${NEXT} setMuted(next); ${SWITCH}.catch(() => warnUser("blocked"));`),
    safe("another function", `${NEXT} later(() => { setMuted(next); }); await ${SWITCH};`),
    {
      name: "React puts an optimistic value back",
      code: `function useCall(room, muted) { const [shown, setShown] = useOptimistic(muted); return async () => { const next = !shown; setShown(next); await ${SWITCH}; }; }`,
      filename: "src/use-call.ts",
    },
    { ...safe("test file", `${NEXT} setMuted(next); await ${SWITCH};`), filename: "src/use-call.test.ts" },
  ],
  invalid: [
    early("before the await", `${NEXT} setMuted(next); await ${SWITCH};`),
    early("before the await, hook of LiveKit", `${NEXT} setMuted(next); await localParticipant?.setMicrophoneEnabled(!next);`),
    early("after a call nobody waits for", `${NEXT} void ${SWITCH}; setMuted(next);`),
    early("plain statement", `${NEXT} ${SWITCH}; setMuted(next);`),
    early("the failure is only logged", `${NEXT} ${SWITCH}.catch((error: unknown) => { console.error("mute failed", error); }); setMuted(next);`),
    early("log helper", `${NEXT} ${SWITCH}.catch(logStudioError); setMuted(next);`),
    early("log helper with a label", `${NEXT} ${SWITCH}.catch(reportError("mute")); setMuted(next);`),
    early("empty handler", `${NEXT} setMuted(next); ${SWITCH}.catch(() => {});`),
    early("named handler of this file that logs", `const quiet = (error) => { console.warn(error); }; ${NEXT} setMuted(next); ${SWITCH}.catch(quiet);`),
    early("waits, but drops the failure", `${NEXT} await ${SWITCH}.catch(console.error); setMuted(next);`),
    early("fire and forget", `${NEXT} fireAndForget(${SWITCH}, "mute"); setMuted(next);`),
    early("try around it that logs", `${NEXT} setMuted(next); try { await ${SWITCH}; } catch (error) { console.warn(error); }`),
    early("try that doesn't wait", `${NEXT} setMuted(next); try { ${SWITCH}; } catch { setMuted(!next); }`),
    early("only when the call is live", `${NEXT} if (room.live) fireAndForget(${SWITCH}, "mute"); setMuted(next);`),
    early("store with an object", `${NEXT} ${SWITCH}.catch(report); setCall({ muted: next });`),
    early("reducer", `${NEXT} dispatch({ kind: "mute", muted: next }); await ${SWITCH};`),
    early("updater function", "void room.localParticipant.setMicrophoneEnabled(muted); setMuted((value) => !value);"),
    early("updater function with an object", `${NEXT} setCall((call) => ({ ...call, muted: next })); await ${SWITCH};`),
    early("catch that logs and leaves", `${NEXT} setMuted(next); try { await ${SWITCH}; } catch (error) { console.error(error); return; }`),
    early("case of a switch", `switch (action) { case "mute": ${NEXT} setMuted(next); await ${SWITCH}; }`),
    early("negated state", "setMuted(!muted); await room.localParticipant.setMicrophoneEnabled(muted);"),
    early("state named after the device", "setMicOn(!micOn); await room.localParticipant.setMicrophoneEnabled(!micOn);"),
    early("camera", "setCameraOn(!cameraOn); await room.localParticipant.setCameraEnabled(!cameraOn);", { actual: "isCameraEnabled", device: "camera", method: "setCameraEnabled" }),
    early("screen share", "setSharing(next); await room.localParticipant.setScreenShareEnabled(next, { audio: true });", { actual: "isScreenShareEnabled", device: "screen share", method: "setScreenShareEnabled" }),
  ],
});
