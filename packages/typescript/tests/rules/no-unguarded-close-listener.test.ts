import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unguarded-close-listener.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

ruleTester().run("no-unguarded-close-listener", rule, {
  valid: [
    {
      name: "LiveKit Room guarded by roomRef.current !== room",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useCall() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const teardown = () => {
            const current = roomRef.current;
            roomRef.current = null;
            void current?.disconnect();
          };
          const start = async (url: string, token: string) => {
            teardown();
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (roomRef.current !== room) return;
              setPhase("ended");
            });
            await room.connect(url, token);
          };
          return { phase, start };
        }
      `,
    },
    {
      name: "LiveKit Room guarded by roomRef.current === room wrapping block",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useCall() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const start = async (url: string, token: string) => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (roomRef.current === room) {
                roomRef.current = null;
                setPhase("ended");
              }
            });
            await room.connect(url, token);
          };
          return { phase, start };
        }
      `,
    },
    {
      name: "LiveKit Room guarded by stale() generation predicate",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useCall() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const seqRef = useRef(0);
          const teardown = () => {
            seqRef.current += 1;
            const current = roomRef.current;
            roomRef.current = null;
            void current?.disconnect();
          };
          const start = async (url: string, token: string) => {
            teardown();
            const seq = seqRef.current;
            const stale = () => seq !== seqRef.current;
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (stale()) return;
              setPhase("ended");
            });
            await room.connect(url, token);
          };
          return { phase, start };
        }
      `,
    },
    {
      name: "LiveKit Room guarded by logical && with !stale()",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useCall() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const attemptRef = useRef(0);
          const start = async (url: string, token: string) => {
            attemptRef.current += 1;
            const attempt = attemptRef.current;
            const stale = () => attempt !== attemptRef.current;
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => !stale() && setPhase("ended"));
            await room.connect(url, token);
          };
          return { phase, start };
        }
      `,
    },
    {
      name: "LiveKit Room guarded by helper-wired callback with !stale()",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        function wireRoom(room: Room, handlers: { readonly onEnded: () => void }) {
          room.on(RoomEvent.Disconnected, handlers.onEnded);
        }
        export function useCall() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const seqRef = useRef(0);
          const start = () => {
            seqRef.current += 1;
            const seq = seqRef.current;
            const stale = () => seq !== seqRef.current;
            const room = new Room();
            roomRef.current = room;
            wireRoom(room, {
              onEnded: () => {
                if (!stale()) setPhase("ended");
              },
            });
          };
          return { phase, start };
        }
      `,
    },
    {
      name: "LiveKit Room guarded by per-instance closed flag set before disconnect",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        let activeRoom: Room | null = null;
        export function openCall(onDisconnected: () => void) {
          const room = new Room();
          activeRoom = room;
          let closed = false;
          room.on(RoomEvent.Disconnected, () => {
            if (closed) return;
            closed = true;
            activeRoom = null;
            onDisconnected();
          });
          return () => {
            closed = true;
            activeRoom = null;
            void room.disconnect();
          };
        }
      `,
    },
    {
      name: "LiveKit Room guarded by class private method checking generation",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        export class Session {
          #room: Room | null = null;
          #generation = 0;
          open(onLost: () => void) {
            this.#generation += 1;
            const generation = this.#generation;
            const room = new Room();
            this.#room = room;
            room.on(RoomEvent.Disconnected, () => {
              this.#lost(generation, onLost);
            });
          }
          #lost(generation: number, onLost: () => void) {
            if (generation !== this.#generation) return;
            this.#room = null;
            onLost();
          }
        }
      `,
    },
    {
      name: "LiveKit Room guarded by wrapper identity comparison (this.#live === call)",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        export class CallEngine {
          #live: { room: Room } | null = null;
          #phase = "idle";
          start() {
            const room = new Room();
            const call = { room };
            this.#live = call;
            room.on(RoomEvent.Disconnected, () => {
              if (this.#live === call) this.#phase = "ended";
            });
          }
        }
      `,
    },
    {
      name: "LiveKit Room guarded by functional updater identity check",
      code: `
        import { Room } from "livekit-client";
        import { useRef, useState } from "react";
        type Call = { status: "idle" } | { status: "open"; room: Room };
        export function useCall() {
          const [call, setCall] = useState<Call>({ status: "idle" });
          const roomRef = useRef<Room | null>(null);
          const start = () => {
            const room = new Room();
            roomRef.current = room;
            room.on("disconnected", () => {
              setCall((current) =>
                current.status === "open" && current.room === room ? { status: "idle" } : current
              );
            });
          };
          return { call, start };
        }
      `,
    },
    {
      name: "LiveKit Room detached via removeAllListeners in teardown",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useCall() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const teardown = () => {
            const room = roomRef.current;
            roomRef.current = null;
            room?.removeAllListeners();
            void room?.disconnect();
          };
          const start = () => {
            teardown();
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              setPhase("ended");
            });
          };
          return { phase, start, teardown };
        }
      `,
    },
    {
      name: "LiveKit Room detached via room.off(RoomEvent.Disconnected, ...) in teardown",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useCall() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const start = () => {
            const room = new Room();
            roomRef.current = room;
            const onDisconnected = () => {
              setPhase("ended");
            };
            room.on(RoomEvent.Disconnected, onDisconnected);
            return () => {
              room.off(RoomEvent.Disconnected, onDisconnected);
              roomRef.current = null;
              void room.disconnect();
            };
          };
          return { phase, start };
        }
      `,
    },
    {
      name: "Constant single-instance LiveKit Room in readonly class field",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        export class OneShotSession {
          readonly #room = new Room();
          ended = false;
          connect() {
            this.#room.on(RoomEvent.Disconnected, () => {
              this.ended = true;
            });
          }
        }
      `,
    },
    {
      name: "Constant single-instance LiveKit Room from useState lazy initializer",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useEffect, useState } from "react";
        export function useSingleRoom() {
          const [room] = useState(() => new Room());
          const [connected, setConnected] = useState(false);
          useEffect(() => {
            const ended = () => setConnected(false);
            room.on(RoomEvent.Disconnected, ended);
            return () => {
              room.off(RoomEvent.Disconnected, ended);
              void room.disconnect();
            };
          }, [room]);
          return { connected };
        }
      `,
    },
    {
      name: "Factory function creating local LiveKit Room with no replaceable slot",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        export async function joinRoom(url: string, token: string, onEnded: () => void) {
          const room = new Room();
          room.on(RoomEvent.Disconnected, () => {
            onEnded();
          });
          await room.connect(url, token);
          return { leave: () => room.disconnect() };
        }
      `,
    },
    {
      name: "WebSocket guarded by wsRef.current !== ws",
      code: `
        import { useRef, useState } from "react";
        export function useStream(url: string) {
          const [status, setStatus] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const open = () => {
            wsRef.current?.close();
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.addEventListener("close", () => {
              if (wsRef.current !== ws) return;
              wsRef.current = null;
              setStatus("closed");
            });
          };
          return { open, status };
        }
      `,
    },
    {
      name: "WebSocket guarded by local cancelled flag inside useEffect cleanup",
      code: `
        import { useEffect, useState } from "react";
        export function useStream(url: string) {
          const [status, setStatus] = useState("idle");
          useEffect(() => {
            let cancelled = false;
            const ws = new WebSocket(url);
            ws.onclose = () => {
              if (cancelled) return;
              setStatus("closed");
            };
            return () => {
              cancelled = true;
              ws.close();
            };
          }, [url]);
          return status;
        }
      `,
    },
    {
      name: "WebSocket detached via onclose = null before closing",
      code: `
        import { useRef, useState } from "react";
        export function useStream(url: string) {
          const [status, setStatus] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const stop = () => {
            if (wsRef.current !== null) {
              wsRef.current.onclose = null;
              wsRef.current.close();
              wsRef.current = null;
            }
          };
          const start = () => {
            stop();
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => setStatus("closed");
          };
          return { start, status, stop };
        }
      `,
    },
    {
      name: "MediaRecorder guarded by AbortSignal option on addEventListener",
      code: `
        import { useRef, useState } from "react";
        export function useCapture() {
          const [state, setState] = useState("idle");
          const sessionRef = useRef<{ controller: AbortController; recorder: MediaRecorder } | null>(null);
          const start = (stream: MediaStream) => {
            sessionRef.current?.controller.abort();
            const controller = new AbortController();
            const recorder = new MediaRecorder(stream);
            sessionRef.current = { controller, recorder };
            recorder.addEventListener(
              "stop",
              () => {
                setState("done");
              },
              { signal: controller.signal },
            );
          };
          return { start, state };
        }
      `,
    },
    {
      name: "MediaRecorder detached in release(session) helper via session.recorder.onstop = null",
      code: `
        import { useRef, useState } from "react";
        interface Session { recorder: MediaRecorder | null }
        function release(session: Session | null) {
          if (session?.recorder) {
            session.recorder.onstop = null;
            session.recorder.stop();
          }
        }
        export function useSampleRecorder() {
          const [state, setState] = useState("idle");
          const sessionRef = useRef<Session | null>(null);
          const reset = () => {
            release(sessionRef.current);
            sessionRef.current = null;
          };
          const start = (stream: MediaStream) => {
            reset();
            const recorder = new MediaRecorder(stream);
            const current: Session = { recorder };
            sessionRef.current = current;
            recorder.onstop = () => {
              release(current);
              sessionRef.current = null;
              setState("recorded");
            };
          };
          return { reset, start, state };
        }
      `,
    },
    {
      name: "MediaRecorder stop listener only resolves a per-instance Promise",
      code: `
        export function openRecorder(stream: MediaStream) {
          const recorder = new MediaRecorder(stream);
          const done = new Promise<void>((resolve) => {
            recorder.addEventListener("stop", () => {
              resolve();
            }, { once: true });
          });
          return { done, recorder };
        }
      `,
    },
    {
      name: "SpeechRecognition guarded by slot identity check",
      code: `
        import { useRef, useState } from "react";
        export function useCaptions() {
          const [listening, setListening] = useState(false);
          const recRef = useRef<SpeechRecognition | null>(null);
          const start = () => {
            recRef.current?.stop();
            const Ctor = window.SpeechRecognition ?? window.webkitSpeechRecognition;
            const rec = new Ctor();
            recRef.current = rec;
            rec.onend = () => {
              if (recRef.current !== rec) return;
              recRef.current = null;
              setListening(false);
            };
          };
          return { listening, start };
        }
      `,
    },
    {
      name: "EventSource error listener only logs without mutating state",
      code: `
        import { useRef } from "react";
        export function useEvents(url: string) {
          const esRef = useRef<EventSource | null>(null);
          const start = () => {
            esRef.current?.close();
            const es = new EventSource(url);
            esRef.current = es;
            es.onerror = (event) => {
              console.warn("sse reconnecting", event);
            };
          };
          return { start };
        }
      `,
    },
    {
      name: "HTMLAudioElement ended listener is NEVER flagged",
      code: `
        import { useRef, useState } from "react";
        export function useAudioPlayer() {
          const [playing, setPlaying] = useState(false);
          const audioRef = useRef<HTMLAudioElement | null>(null);
          const play = (src: string) => {
            audioRef.current?.pause();
            const audio = new Audio(src);
            audioRef.current = audio;
            audio.addEventListener("ended", () => {
              setPlaying(false);
            });
            void audio.play();
          };
          return { play, playing };
        }
      `,
    },
    {
      name: "SpeechSynthesisUtterance end listener is NEVER flagged",
      code: `
        import { useRef, useState } from "react";
        export function useTts() {
          const [speaking, setSpeaking] = useState(false);
          const uttRef = useRef<SpeechSynthesisUtterance | null>(null);
          const speak = (text: string) => {
            const utt = new SpeechSynthesisUtterance(text);
            uttRef.current = utt;
            utt.addEventListener("end", () => {
              setSpeaking(false);
            });
            window.speechSynthesis.speak(utt);
          };
          return { speak, speaking };
        }
      `,
    },
    {
      name: "Listener clearing only a helper-local timer is ignored",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef } from "react";
        function giveUpWhenDropped(lkRoom: Room, giveUp: () => void): void {
          let timer: ReturnType<typeof setTimeout> | null = null;
          const returned = () => {
            if (timer !== null) clearTimeout(timer);
            timer = null;
          };
          lkRoom.on(RoomEvent.Reconnecting, () => {
            timer ??= setTimeout(giveUp, 5000);
          });
          lkRoom.on(RoomEvent.Disconnected, returned);
        }
        export function useWatcher() {
          const roomRef = useRef<Room | null>(null);
          const start = () => {
            const room = new Room();
            roomRef.current = room;
            giveUpWhenDropped(room, () => {
              roomRef.current = null;
            });
          };
          return { start };
        }
      `,
    },
    {
      name: "React docs ignore flag and tearingDownRef / isUnmountedRef guards",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useEffect, useRef, useState } from "react";
        export function useEffectIgnoreAndRefFlags(url: string, token: string) {
          const [status, setStatus] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const roomRef = useRef<Room | null>(null);
          const tearingDownRef = useRef(false);
          const isUnmountedRef = useRef(false);
          useEffect(() => {
            let ignore = false;
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              if (ignore) return;
              setStatus("closed");
            };
            return () => {
              ignore = true;
              wsRef.current = null;
              ws.close();
            };
          }, [url]);
          const start = async () => {
            tearingDownRef.current = false;
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (tearingDownRef.current || isUnmountedRef.current) return;
              setStatus("ended");
            });
            await room.connect(url, token);
          };
          return { start, status };
        }
      `,
    },
    {
      name: "AbortSignal passed via local const listenerOpts variable",
      code: `
        import { useRef, useState } from "react";
        export function useSignalVar(url: string) {
          const [status, setStatus] = useState("closed");
          const wsRef = useRef<WebSocket | null>(null);
          const acRef = useRef<AbortController | null>(null);
          const start = () => {
            acRef.current?.abort();
            const ac = new AbortController();
            acRef.current = ac;
            const listenerOpts = { signal: ac.signal };
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.addEventListener("close", () => setStatus("closed"), listenerOpts);
          };
          return { start, status };
        }
      `,
    },
    {
      name: "Unique Symbol() and crypto.randomUUID() token guards",
      code: `
        import { useRef, useState } from "react";
        export function useUniqueTokens(url: string) {
          const [status, setStatus] = useState("closed");
          const wsRef = useRef<WebSocket | null>(null);
          const activeRef = useRef<symbol | null>(null);
          const latestRef = useRef<string | null>(null);
          const connectSymbol = () => {
            const marker = Symbol("ws");
            activeRef.current = marker;
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              if (activeRef.current !== marker) return;
              setStatus("closed");
            };
          };
          const connectUuid = () => {
            const id = crypto.randomUUID();
            latestRef.current = id;
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              if (latestRef.current !== id) return;
              setStatus("closed");
            };
          };
          return { connectSymbol, connectUuid, status };
        }
      `,
    },
    {
      name: "Session container populated via session.recorder = recorder guarded by active.current !== session",
      code: `
        import { useRef, useState } from "react";
        interface Session { recorder: MediaRecorder | null }
        export function useContainerGuard() {
          const [phase, setPhase] = useState("idle");
          const active = useRef<Session | null>(null);
          const start = (stream: MediaStream) => {
            const session: Session = { recorder: null };
            active.current = session;
            const recorder = new MediaRecorder(stream);
            session.recorder = recorder;
            recorder.onstop = () => {
              if (active.current !== session) return;
              active.current = null;
              setPhase("idle");
            };
          };
          return { phase, start };
        }
      `,
    },
    {
      name: "Class helper methods for detach (this.detach(rec)) and identity predicate (this.isCurrentRoom(room))",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        export class ClassGuardedController {
          public phase = "idle";
          private recorder: MediaRecorder | null = null;
          private room: Room | null = null;
          public startRecorder(stream: MediaStream): void {
            this.stopRecorder();
            const rec = new MediaRecorder(stream);
            this.recorder = rec;
            rec.onstop = () => { this.phase = "idle"; };
          }
          public stopRecorder(): void {
            const rec = this.recorder;
            this.recorder = null;
            if (rec !== null) {
              this.detach(rec);
              rec.stop();
            }
          }
          private detach(rec: MediaRecorder): void {
            rec.onstop = null;
          }
          public connectRoom(): void {
            const room = new Room();
            this.room = room;
            room.on(RoomEvent.Disconnected, () => {
              if (!this.isCurrentRoom(room)) return;
              this.phase = "ended";
            });
          }
          private isCurrentRoom(candidate: Room): boolean {
            return this.room === candidate;
          }
        }
      `,
    },
    {
      name: "Zero-arg identity closure predicate checking roomRef.current === room",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useClosureGuard() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const start = () => {
            const room = new Room();
            roomRef.current = room;
            const isStillOurs = () => roomRef.current === room;
            room.on(RoomEvent.Disconnected, () => {
              if (!isStillOurs()) return;
              setPhase("ended");
            });
          };
          return { phase, start };
        }
      `,
    },
    {
      name: "Delegated helper mutating only per-instance wrapper and guarding outer slot (markDead(session))",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        interface Session { dead: boolean; lk: Room }
        let current: Session | null = null;
        function markDead(session: Session): void {
          session.dead = true;
          if (current === session) current = null;
        }
        export function openSession() {
          const lk = new Room();
          const session: Session = { dead: false, lk };
          lk.on(RoomEvent.Disconnected, () => {
            markDead(session);
          });
          current = session;
          return session;
        }
      `,
    },
    {
      name: "if/else, nested if, EventSource CLOSED + guard, and switch cases with guards",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useControlFlowGuards(url: string) {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const wsRef = useRef<WebSocket | null>(null);
          const esRef = useRef<EventSource | null>(null);
          const startIfElse = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (roomRef.current === room) {
                setPhase("ended");
              } else {
                console.debug("stale");
              }
            });
          };
          const startIfReturnElse = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (roomRef.current !== room) return;
              else setPhase("ended");
            });
          };
          const startNestedEs = () => {
            const es = new EventSource(url);
            esRef.current = es;
            es.onerror = () => {
              if (es.readyState === EventSource.CLOSED) {
                if (esRef.current !== es) return;
                setPhase("closed");
              }
            };
          };
          const startSwitch = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.addEventListener("close", (event) => {
              switch (event.code) {
                case 1000:
                  if (wsRef.current === ws) setPhase("closed");
                  break;
                default:
                  if (wsRef.current === ws) setPhase("error");
                  break;
              }
            });
          };
          return { phase, startIfElse, startIfReturnElse, startNestedEs, startSwitch };
        }
      `,
    },
    {
      name: "Const guard boolean alias and destructured ref",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useConstAndDestructured(url: string) {
          const [phase, setPhase] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const roomRef = useRef<Room | null>(null);
          const startConstBool = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              const isCurrentSocket = wsRef.current === ws;
              if (!isCurrentSocket) return;
              setPhase("closed");
            };
          };
          const startDestructured = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              const { current } = roomRef;
              if (current !== room) return;
              setPhase("ended");
            });
          };
          return { phase, startConstBool, startDestructured };
        }
      `,
    },
    {
      name: "Pure local helper before guard and local guarded settle closure",
      code: `
        import { useRef, useState } from "react";
        function formatCloseReason(code: number): string {
          return code === 1000 ? "normal" : \`code-\${String(code)}\`;
        }
        export function usePureAndSettle(url: string) {
          const [error, setError] = useState<string | null>(null);
          const [recording, setRecording] = useState<{ kind: string; recorder?: MediaRecorder }>({ kind: "idle" });
          const wsRef = useRef<WebSocket | null>(null);
          const recorderRef = useRef<MediaRecorder | null>(null);
          const startWs = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.addEventListener("close", (event) => {
              const reason = formatCloseReason(event.code);
              if (wsRef.current !== ws) return;
              setError(reason);
            });
          };
          const startRec = (stream: MediaStream) => {
            const recorder = new MediaRecorder(stream);
            recorderRef.current = recorder;
            recorder.onstop = () => {
              const settle = (next: { kind: string }) =>
                setRecording((current) => (current.recorder === recorder ? next : current));
              settle({ kind: "ready" });
            };
          };
          return { error, recording, startRec, startWs };
        }
      `,
    },
    {
      name: "useEffect object-property cleanup flag and spread AbortSignal options",
      code: `
        import { useEffect, useRef, useState } from "react";
        export function useObjectFlagAndSpread(url: string) {
          const [status, setStatus] = useState("closed");
          const wsRef = useRef<WebSocket | null>(null);
          const acRef = useRef<AbortController | null>(null);
          useEffect(() => {
            const state = { live: true };
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              if (!state.live) return;
              setStatus("closed");
            };
            return () => {
              state.live = false;
              wsRef.current = null;
              ws.close();
            };
          }, [url]);
          const connectSpread = () => {
            acRef.current?.abort();
            const ac = new AbortController();
            acRef.current = ac;
            const baseOpts = { signal: ac.signal };
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.addEventListener("close", () => setStatus("closed"), { ...baseOpts, once: true });
          };
          return { connectSpread, status };
        }
      `,
    },
    {
      name: "Per-attempt local resource cleanup before stale guard (tracks, heartbeat, DOM nodes, abort, closed flag)",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function usePerAttemptCleanup(url: string) {
          const [status, setStatus] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const roomRef = useRef<Room | null>(null);
          const recRef = useRef<MediaRecorder | null>(null);
          const connectWs = () => {
            let heartbeat: ReturnType<typeof setInterval> | null = null;
            const ac = new AbortController();
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onopen = () => { heartbeat = setInterval(() => ws.send("ping"), 1000); };
            ws.onclose = () => {
              if (heartbeat !== null) {
                clearInterval(heartbeat);
                heartbeat = null;
              }
              ac.abort();
              if (wsRef.current !== ws) return;
              wsRef.current = null;
              setStatus("closed");
            };
          };
          const startRoom = () => {
            const attached: HTMLMediaElement[] = [];
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              for (const el of attached) el.remove();
              attached.length = 0;
              if (roomRef.current !== room) return;
              roomRef.current = null;
              setStatus("ended");
            });
          };
          const startRecorder = async () => {
            const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
            const recorder = new MediaRecorder(stream);
            recRef.current = recorder;
            recorder.onstop = () => {
              for (const track of stream.getTracks()) track.stop();
              if (recRef.current !== recorder) return;
              recRef.current = null;
              setStatus("idle");
            };
          };
          return { connectWs, startRecorder, startRoom, status };
        }
      `,
    },
    {
      name: "Idempotent closed-flag swap before early return",
      code: `
        let activeWs: WebSocket | null = null;
        export function openChannel(url: string, onDone: () => void) {
          const ws = new WebSocket(url);
          activeWs = ws;
          let closed = false;
          ws.onclose = () => {
            const alreadyClosed = closed;
            closed = true;
            if (alreadyClosed) return;
            activeWs = null;
            onDone();
          };
          return () => {
            closed = true;
            activeWs = null;
            ws.close();
          };
        }
      `,
    },
    {
      name: "Pure read-only accessors in logging and Promise resolution, plus event.currentTarget identity guard",
      code: `
        import { useRef, useState } from "react";
        export function useReadOnlyAndCurrentTarget(url: string) {
          const [status, setStatus] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const recRef = useRef<MediaRecorder | null>(null);
          const debugLog = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.addEventListener("close", (event) => {
              console.info(url.trim(), event.code);
            });
          };
          const recordClip = (stream: MediaStream) => {
            const rec = new MediaRecorder(stream);
            recRef.current = rec;
            return new Promise<Blob>((resolve) => {
              const chunks: Blob[] = [];
              rec.onstop = () => resolve(new Blob(chunks.filter((c) => c.size > 0)));
            });
          };
          const guardedCurrentTarget = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.addEventListener("close", (event) => {
              if (wsRef.current !== event.currentTarget) return;
              wsRef.current = null;
              setStatus("closed");
            });
          };
          return { debugLog, guardedCurrentTarget, recordClip, status };
        }
      `,
    },
    {
      name: "Explicit boolean literal comparisons on guard flags and predicates",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useEffect, useRef, useState } from "react";
        export function useExplicitBoolGuards(url: string) {
          const [status, setStatus] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const roomRef = useRef<Room | null>(null);
          const genRef = useRef(0);
          const mountedRef = useRef(true);
          useEffect(() => {
            let cancelled = false;
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              if (cancelled === true) return;
              setStatus("closed");
            };
            return () => {
              cancelled = true;
              wsRef.current = null;
              ws.close();
            };
          }, [url]);
          const startRoom = () => {
            genRef.current += 1;
            const gen = genRef.current;
            const stale = () => gen !== genRef.current;
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (stale() === false) setStatus("ended");
            });
          };
          const connectMounted = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              if (mountedRef.current === false) return;
              setStatus("closed");
            };
          };
          return { connectMounted, startRoom, status };
        }
      `,
    },
    {
      name: "Single-use class creating WebSocket only in constructor and nulling in dispose",
      code: `
        export class SingleShotSocket {
          private ws: WebSocket | null = null;
          public closed = false;
          constructor(url: string) {
            const ws = new WebSocket(url);
            this.ws = ws;
            ws.onclose = () => {
              this.closed = true;
            };
          }
          dispose(): void {
            this.ws?.close();
            this.ws = null;
          }
        }
      `,
    },
  ],
  invalid: [
    {
      name: "LiveKit Room unguarded Disconnected with functional phase updater still clobbers restarted session",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useVoiceOverlay() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const teardown = () => {
            const current = roomRef.current;
            roomRef.current = null;
            void current?.disconnect();
          };
          const start = async (url: string, token: string) => {
            teardown();
            setPhase("connecting");
            const lkRoom = new Room();
            roomRef.current = lkRoom;
            lkRoom.on(RoomEvent.Disconnected, () => {
              setPhase((p) => (p === "connected" || p === "connecting" ? "ended" : p));
            });
            await lkRoom.connect(url, token);
          };
          return { phase, start };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "LiveKit Room unguarded Disconnected overwrites catch failure state",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useWebCall() {
          const [state, setState] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const cleanup = () => {
            const room = roomRef.current;
            roomRef.current = null;
            void room?.disconnect();
          };
          const start = async (url: string, token: string) => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              setState("ended");
            });
            try {
              await room.connect(url, token);
            } catch {
              cleanup();
              setState("failed");
            }
          };
          return { start, state };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "LiveKit Room wired via helper returning room into ref with unguarded handlers.onEnded",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        async function connect(handlers: { readonly onEnded: () => void }) {
          const room = new Room();
          room.on(RoomEvent.Disconnected, handlers.onEnded);
          return { room };
        }
        export function useAgentCall() {
          const [state, setState] = useState("idle");
          const room = useRef<Room | null>(null);
          const close = () => {
            const current = room.current;
            room.current = null;
            void current?.disconnect();
          };
          const start = async () => {
            const connected = await connect({
              onEnded: () => {
                setState("ended");
              },
            });
            room.current = connected.room;
          };
          return { close, start, state };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "LiveKit Room wired via local nested wireRoom(target) helper without guard",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useCall() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const start = () => {
            const livekit = new Room();
            roomRef.current = livekit;
            wireRoom(livekit);
            function wireRoom(target: Room) {
              target.on(RoomEvent.Disconnected, () => {
                setPhase("ended");
              });
            }
          };
          return { phase, start };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "WebSocket module controller clears shared ROOM.socket before calling retry()",
      code: `
        const ROOM: { open: boolean; socket: WebSocket | null; stopped: boolean } = {
          open: false,
          socket: null,
          stopped: false,
        };
        function retry() {
          if (ROOM.stopped) return;
          setTimeout(connect, 1000);
        }
        export function close() {
          const socket = ROOM.socket;
          ROOM.socket = null;
          socket?.close();
        }
        export function connect() {
          const socket = new WebSocket("wss://example.com");
          ROOM.socket = socket;
          socket.addEventListener("close", (event) => {
            ROOM.open = false;
            ROOM.socket = null;
            if (event.code !== 1008) retry();
          });
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "WebSocket onclose unguarded on replaceable ref slot",
      code: `
        import { useRef, useState } from "react";
        export function useSocket(url: string) {
          const [status, setStatus] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const start = () => {
            wsRef.current?.close();
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              setStatus("closed");
            };
          };
          return { start, status };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "WebSocket unguarded inside re-runnable useEffect with cleanup closing ws",
      code: `
        import { useEffect, useState } from "react";
        export function useSocket(url: string) {
          const [status, setStatus] = useState("idle");
          useEffect(() => {
            const ws = new WebSocket(url);
            ws.onclose = () => {
              setStatus("closed");
            };
            return () => {
              ws.close();
            };
          }, [url]);
          return status;
        }
      `,
      errors: [{ messageId: "unguardedEffectCloseListener" }],
    },
    {
      name: "EventSource onerror mutates terminal state without guard on replaceable ref",
      code: `
        import { useRef, useState } from "react";
        export function useFeed(url: string) {
          const [status, setStatus] = useState("idle");
          const esRef = useRef<EventSource | null>(null);
          const stop = () => {
            esRef.current?.close();
            esRef.current = null;
          };
          const start = () => {
            stop();
            const es = new EventSource(url);
            esRef.current = es;
            es.onerror = () => {
              es.close();
              setStatus("failed");
            };
          };
          return { start, status, stop };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "MediaRecorder onstop mutates shared state without guard or detachment",
      code: `
        import { useRef, useState } from "react";
        export function useRecorder() {
          const [status, setStatus] = useState("idle");
          const recorderRef = useRef<MediaRecorder | null>(null);
          const stop = () => {
            recorderRef.current?.stop();
            recorderRef.current = null;
          };
          const start = (stream: MediaStream) => {
            stop();
            const recorder = new MediaRecorder(stream);
            recorderRef.current = recorder;
            recorder.onstop = () => {
              setStatus("idle");
            };
          };
          return { start, status, stop };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "SpeechRecognition onend mutates shared state without guard or detachment",
      code: `
        import { useRef, useState } from "react";
        export function useSpeech() {
          const [listening, setListening] = useState(false);
          const recRef = useRef<SpeechRecognition | null>(null);
          const stop = () => {
            recRef.current?.stop();
            recRef.current = null;
          };
          const start = () => {
            stop();
            const Ctor = window.SpeechRecognition ?? window.webkitSpeechRecognition;
            const rec = new Ctor();
            recRef.current = rec;
            rec.onend = () => {
              setListening(false);
            };
          };
          return { listening, start, stop };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "Unrelated helper detaching another WebSocket does not silence unguarded listener",
      code: `
        import { useRef, useState } from "react";
        function detachOther(otherWs: WebSocket) {
          otherWs.onclose = null;
        }
        export function useSocket(url: string) {
          const [status, setStatus] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const start = () => {
            wsRef.current?.close();
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              setStatus("closed");
            };
          };
          return { detachOther, start, status };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "Aliased RoomEvent import, dynamic aliased import, and const event variables",
      code: `
        import { Room as LKRoom, RoomEvent as Ev } from "livekit-client";
        import { useRef, useState } from "react";
        export function useAliasedEvents() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<LKRoom | null>(null);
          const startStatic = () => {
            const room = new LKRoom();
            roomRef.current = room;
            room.on(Ev.Disconnected, () => setPhase("ended"));
          };
          const startDynamic = async () => {
            const { Room: LiveRoom, RoomEvent: LKEvent } = await import("livekit-client");
            const room = new LiveRoom();
            roomRef.current = room;
            const DISCONNECT_EVT = LKEvent.Disconnected;
            room.on(DISCONNECT_EVT, () => setPhase("ended"));
          };
          const startConstString = () => {
            const room = new LKRoom();
            roomRef.current = room;
            const EVT = "disconnected";
            room.on(EVT, () => setPhase("ended"));
          };
          return { phase, startConstString, startDynamic, startStatic };
        }
      `,
      errors: [
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
      ],
    },
    {
      name: "Ambient declare const SpeechRecognition and arrow getter",
      code: `
        import { useRef, useState } from "react";
        interface SpeechRec { abort: () => void; onend: (() => void) | null }
        declare const SpeechRecognition: new () => SpeechRec;
        const getSpeechCtor = () => window.SpeechRecognition ?? window.webkitSpeechRecognition ?? null;
        export function useAmbientSpeech() {
          const [listening, setListening] = useState(false);
          const recRef = useRef<SpeechRec | null>(null);
          const startAmbient = () => {
            const rec = new SpeechRecognition();
            recRef.current = rec;
            rec.onend = () => setListening(false);
          };
          const startArrow = () => {
            const Ctor = getSpeechCtor();
            if (!Ctor) return;
            const rec = new Ctor();
            recRef.current = rec;
            rec.onend = () => setListening(false);
          };
          return { listening, startAmbient, startArrow };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }, { messageId: "unguardedCloseListener" }],
    },
    {
      name: "Escapes: filter(row.room !== room), event.target === ws, and partial guard before setPhase",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useIdentityEscapes(url: string) {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const wsRef = useRef<WebSocket | null>(null);
          const rowsRef = useRef<{ room: Room }[]>([]);
          const startFilter = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              rowsRef.current = rowsRef.current.filter((row) => row.room !== room);
              setPhase("ended");
            });
          };
          const startEventTarget = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.addEventListener("close", (event) => {
              if (event.target === ws) setPhase("ended");
            });
          };
          const startPartialGuard = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (roomRef.current === room) roomRef.current = null;
              setPhase("ended");
            });
          };
          return { phase, startEventTarget, startFilter, startPartialGuard };
        }
      `,
      errors: [
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
      ],
    },
    {
      name: "Escapes: MediaStream.active and HTMLAudioElement.ended after unguarded setPhase",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useMediaPropertyEscapes(url: string) {
          const [phase, setPhase] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const roomRef = useRef<Room | null>(null);
          const streamRef = useRef<MediaStream | null>(null);
          const audioRef = useRef<HTMLAudioElement | null>(null);
          const startWs = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.addEventListener("close", () => {
              setPhase("ended");
              if (streamRef.current?.active) streamRef.current.getTracks().forEach((t) => t.stop());
            });
          };
          const startRoom = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              setPhase("ended");
              if (audioRef.current?.ended) audioRef.current.remove();
            });
          };
          return { phase, startRoom, startWs };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }, { messageId: "unguardedCloseListener" }],
    },
    {
      name: "Escape: guarded sibling helper alongside unguarded helper",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useMixedDelegation() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const start = () => {
            const room = new Room();
            roomRef.current = room;
            const clearIfCurrent = () => {
              if (roomRef.current !== room) return;
              roomRef.current = null;
            };
            const endSession = () => {
              setPhase("ended");
            };
            room.on(RoomEvent.Disconnected, () => {
              clearIfCurrent();
              endSession();
            });
          };
          return { phase, start };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "Nullish coalescing fallback, local factory, and slot alias",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        function createVoiceRoom(): Room {
          const room = new Room();
          return room;
        }
        export function useCreationVariants() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const preparedRef = useRef<Room | null>(null);
          const startFallback = () => {
            const room = preparedRef.current ?? new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => setPhase("ended"));
          };
          const startFactory = () => {
            const room = createVoiceRoom();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => setPhase("ended"));
          };
          const startSlotAlias = () => {
            roomRef.current = new Room();
            const active = roomRef.current;
            active.on(RoomEvent.Disconnected, () => setPhase("ended"));
          };
          return { phase, startFactory, startFallback, startSlotAlias };
        }
      `,
      errors: [
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
      ],
    },
    {
      name: "Class private wiring method and destructured wiring helper",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export class ClassWired {
          public phase = "idle";
          private room: Room | null = null;
          public start() {
            const room = new Room();
            this.room = room;
            this.#wireRoom(room);
          }
          #wireRoom(room: Room) {
            room.on(RoomEvent.Disconnected, () => { this.phase = "ended"; });
          }
        }
        export function useDestructuredWire() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          function wireRoom({ room }: { room: Room }) {
            room.on(RoomEvent.Disconnected, () => setPhase("ended"));
          }
          const start = () => {
            const room = new Room();
            roomRef.current = room;
            wireRoom({ room });
          };
          return { phase, start };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }, { messageId: "unguardedCloseListener" }],
    },
    {
      name: "Broken detachment: anonymous arrow in off() and removeAllListeners() after disconnect()",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useWrongOff() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const teardown = () => {
            const room = roomRef.current;
            roomRef.current = null;
            if (room) {
              room.off(RoomEvent.Disconnected, () => undefined);
              void room.disconnect();
            }
          };
          const start = () => {
            teardown();
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => setPhase("ended"));
          };
          return { phase, start };
        }
        export function useLateDetach() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const teardown = () => {
            const room = roomRef.current;
            roomRef.current = null;
            if (room) {
              void room.disconnect();
              room.removeAllListeners();
            }
          };
          const start = () => {
            teardown();
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => setPhase("ended"));
          };
          return { phase, start };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }, { messageId: "unguardedCloseListener" }],
    },
    {
      name: "Weakened boolean guards, mutating stale ternary branch, and inverted guard",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function usePolarityEscapes() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const startWeakenedOr = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (roomRef.current === room || phase === "connecting") setPhase("ended");
            });
          };
          const startWeakenedAndReturn = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (roomRef.current !== room && phase === "idle") return;
              setPhase("ended");
            });
          };
          const startMutatingTernary = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              roomRef.current === room ? setPhase("ended") : setPhase("idle");
            });
          };
          const startInverted = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (roomRef.current === room) return;
              setPhase("ended");
            });
          };
          return { phase, startInverted, startMutatingTernary, startWeakenedAndReturn, startWeakenedOr };
        }
      `,
      errors: [
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
      ],
    },
    {
      name: "Frozen React useState boolean flag does not guard stale closure",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useFrozenStateFlag(url: string) {
          const [phase, setPhase] = useState("idle");
          const [ended, setEnded] = useState(false);
          const [active] = useState(true);
          const roomRef = useRef<Room | null>(null);
          const wsRef = useRef<WebSocket | null>(null);
          const startRoom = () => {
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => {
              if (ended) return;
              setEnded(true);
              setPhase("ended");
            });
          };
          const startWs = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              if (active) setPhase("ended");
            };
          };
          return { phase, startRoom, startWs };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }, { messageId: "unguardedCloseListener" }],
    },
    {
      name: "Direct-return factories without intermediate variable",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        const createVoiceRoom = () => new Room();
        function makeSocket(url: string): WebSocket {
          return new WebSocket(url);
        }
        export function useDirectFactories(url: string) {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const wsRef = useRef<WebSocket | null>(null);
          const startRoom = () => {
            const room = createVoiceRoom();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => setPhase("ended"));
          };
          const startWs = () => {
            const ws = makeSocket(url);
            wsRef.current = ws;
            ws.onclose = () => setPhase("closed");
          };
          return { phase, startRoom, startWs };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }, { messageId: "unguardedCloseListener" }],
    },
    {
      name: "Class arrow field handler and bound class method handler",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        export class FieldAndBoundHandlers {
          public status = "idle";
          #ws: WebSocket | null = null;
          private room: Room | null = null;
          #onClose = () => {
            this.#ws = null;
            this.status = "closed";
          };
          public connectWs(url: string) {
            const ws = new WebSocket(url);
            this.#ws = ws;
            ws.addEventListener("close", this.#onClose);
          }
          public connectRoom() {
            const room = new Room();
            this.room = room;
            room.on(RoomEvent.Disconnected, this.onDisconnected.bind(this));
          }
          private onDisconnected() {
            this.status = "ended";
          }
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }, { messageId: "unguardedCloseListener" }],
    },
    {
      name: "Detach in finally after disconnect() in try block",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useFinallyDetach() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const teardown = () => {
            const room = roomRef.current;
            roomRef.current = null;
            if (!room) return;
            try {
              void room.disconnect();
            } finally {
              room.removeAllListeners();
            }
          };
          const start = () => {
            teardown();
            const room = new Room();
            roomRef.current = room;
            room.on(RoomEvent.Disconnected, () => setPhase("ended"));
          };
          return { phase, start };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "Recursive predicates and cyclic const aliases do not crash and still report unguarded listeners",
      code: `
        import { useRef, useState } from "react";
        interface TreeNode { active: boolean; parent: TreeNode | null }
        function hasActiveAncestor(node: TreeNode | null): boolean {
          return node !== null && (node.active || hasActiveAncestor(node.parent));
        }
        export function useCycleSafety(url: string, node: TreeNode | null) {
          const [status, setStatus] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const startRecursive = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              if (hasActiveAncestor(node)) setStatus("closed");
            };
          };
          const startCyclicNeg = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              const a: boolean = !b;
              const b: boolean = !a;
              if (a) return;
              setStatus("closed");
            };
          };
          const startCyclicThree = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              const a: boolean = b;
              const b: boolean = c;
              const c: boolean = a;
              if (a) return;
              setStatus("closed");
            };
          };
          return { startCyclicNeg, startCyclicThree, startRecursive, status };
        }
      `,
      errors: [
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
        { messageId: "unguardedCloseListener" },
      ],
    },
    {
      name: "Stale early-exit branch mutating shared state before returning is reported",
      code: `
        import { useRef, useState } from "react";
        export function useStaleBranchMutates(url: string) {
          const [status, setStatus] = useState("idle");
          const wsRef = useRef<WebSocket | null>(null);
          const start = () => {
            const ws = new WebSocket(url);
            wsRef.current = ws;
            ws.onclose = () => {
              if (wsRef.current !== ws) {
                setStatus("stale-clobber");
                return;
              }
              setStatus("closed");
            };
          };
          return { start, status };
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }],
    },
    {
      name: "Broken detachment via fresh .bind(this) in off() and .disconnect().finally(() => removeAllListeners())",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        export class BrokenDetachBind {
          public phase = "idle";
          private room: Room | null = null;
          public start(): void {
            this.stop();
            const room = new Room();
            this.room = room;
            room.on(RoomEvent.Disconnected, this.onDisc.bind(this));
          }
          public stop(): void {
            const room = this.room;
            this.room = null;
            room?.off(RoomEvent.Disconnected, this.onDisc.bind(this));
            void room?.disconnect();
          }
          private onDisc(): void {
            this.phase = "ended";
          }
        }
        export class BrokenDetachPromiseFinally {
          public phase = "idle";
          private room: Room | null = null;
          public start(): void {
            this.stop();
            const room = new Room();
            this.room = room;
            room.on(RoomEvent.Disconnected, () => {
              this.phase = "ended";
            });
          }
          public stop(): void {
            const room = this.room;
            this.room = null;
            void room?.disconnect().finally(() => room.removeAllListeners());
          }
        }
      `,
      errors: [{ messageId: "unguardedCloseListener" }, { messageId: "unguardedCloseListener" }],
    },
    {
      name: "Block-scoped room variable avoids out-of-scope guard variable name in message",
      code: `
        import { Room, RoomEvent } from "livekit-client";
        import { useRef, useState } from "react";
        export function useBlockScopedRoom() {
          const [phase, setPhase] = useState("idle");
          const roomRef = useRef<Room | null>(null);
          const start = (flag: boolean) => {
            if (flag) {
              const innerRoom = new Room();
              roomRef.current = innerRoom;
              wire(innerRoom);
            }
            function wire(target: Room) {
              target.on(RoomEvent.Disconnected, () => {
                setPhase("ended");
              });
            }
          };
          return { phase, start };
        }
      `,
      errors: [
        {
          messageId: "unguardedCloseListener",
          data: {
            event: "RoomEvent.Disconnected",
            resource: "Room",
            slot: "roomRef.current",
            cause:
              "Because `disconnect()` emits `RoomEvent.Disconnected` asynchronously, a superseded `Room` can end a newly started session or overwrite a failure state.",
            fix: "Guard the listener by checking that `roomRef.current` still matches this instance (or a generation/cancelled flag), or detach the listener before tearing down.",
          },
        },
      ],
    },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unguarded-close-listener"])).resolves.toBeGreaterThan(0);
});
