/**
 * @fileoverview no-awaited-sound-before-microphone — report a LiveKit call that waits for `room.startAudio()` before it
 * opens the microphone.
 *
 * On an iPhone, `startAudio()` also plays a silent element, and that promise can stay pending until the page records.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { contains, isFunction, outerExpression, parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { enclosingFunction, stableFunction } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { isProductCode } from "./_server-reads.js";

const NAME = "no-awaited-sound-before-microphone";
const OPENERS: ReadonlySet<string> = new Set(["createLocalAudioTrack", "createLocalTracks", "enableCameraAndMicrophone", "getUserMedia", "setMicrophoneEnabled"]);
/** Unlike `Promise.race`, these wait for every promise. */
const WAITS_FOR_ALL: ReadonlySet<string | null> = new Set(["all", "allSettled"]);
const SETTLES: ReadonlySet<string | null> = new Set(["catch", "finally", "then"]);

type Owner = ReturnType<typeof enclosingFunction>;
interface LocalCall {
  readonly call: ESTree.CallExpression;
  readonly target: Owner;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Open the microphone before waiting for a LiveKit room's sound", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noAwaitedSoundBeforeMicrophone:
        "On an iPhone this promise can stay pending forever. The microphone below then never opens, and a `catch` does not help. Open the microphone first and don't wait for the sound. If the sound has to start with the user's tap, call `startAudio()` in the tap handler before its first `await`, also without waiting.",
    },
  },
  createOnce(context) {
    let sounds: ESTree.CallExpression[] = [];
    let openers: ESTree.CallExpression[] = [];
    let localCalls: LocalCall[] = [];
    return {
      before(): boolean | void {
        sounds = [];
        openers = [];
        localCalls = [];
        const { text } = context.sourceCode;
        if (!text.includes("startAudio") || !text.includes("livekit-client") || !isProductCode(context)) return false;
      },
      CallExpression(node): void {
        const callee = unwrapExpression(node.callee);
        const name = callee.type === "Identifier" ? callee.name : callee.type === "MemberExpression" ? getPropertyName(callee) : null;
        if (name === "startAudio" && callee.type === "MemberExpression") sounds.push(node);
        else if (name !== null && OPENERS.has(name) && asksForSound(name, node.arguments[0])) openers.push(node);
        else if (callee.type === "Identifier") localCalls.push({ call: node, target: stableFunction(context.sourceCode, callee) });
      },
      "Program:exit"(): void {
        const recorders = new Set(openers.map(enclosingFunction));
        const opened = [...openers, ...localCalls.filter(({ target }) => target !== null && recorders.has(target)).map(({ call }) => call)];
        const callers = Map.groupBy(localCalls, ({ target }) => target);
        const late = new Set<Node>();
        for (const sound of sounds) {
          const owner = enclosingFunction(sound);
          if (waitOf(sound) === null) continue;
          const isHelper = owner !== null && !opened.some((opener) => enclosingFunction(opener) === owner);
          const steps = isHelper ? (callers.get(owner) ?? []).map(({ call }) => call) : [sound];
          for (const step of steps) if (holdsMicrophone(step, opened, context.sourceCode.text)) late.add(step);
        }
        for (const node of late) context.report({ node, messageId: "noAwaitedSoundBeforeMicrophone" });
      },
    };
  },
});

// `setMicrophoneEnabled(false)`, `getUserMedia({ video: true })` and `createLocalTracks({ audio: false })` record no sound.
function asksForSound(name: string, input: Node | undefined): boolean {
  const first = input === undefined ? null : unwrapExpression(input);
  if (name === "setMicrophoneEnabled") return first !== null && !isFalse(first);
  if (name === "createLocalAudioTrack" || name === "enableCameraAndMicrophone") return true;
  const entries = first?.type === "ObjectExpression" ? first.properties : [];
  const audio = entries.find((entry) => entry.type === "Property" && getPropertyName(entry) === "audio");
  // Unlike the browser, LiveKit records sound unless told not to.
  return audio?.type === "Property" ? !isFalse(audio.value) : name === "createLocalTracks";
}

function isFalse(node: Node): boolean {
  return node.type === "Literal" && node.value === false;
}

// Whether the function opens the microphone only after it has waited for this step.
function holdsMicrophone(step: Node, opened: readonly Node[], text: string): boolean {
  const wait = waitOf(step);
  if (wait?.type !== "AwaitExpression") return false;
  const owner = enclosingFunction(step);
  const own = opened.filter((opener) => enclosingFunction(opener) === owner);
  // A page that only asks for permission stops the track again.
  const isOpen = own.some((opener) => opener.range[0] < wait.range[1] && !text.slice(opener.range[1], wait.range[0]).includes(".stop("));
  return !isOpen && own.some((opener) => opener.range[0] >= wait.range[1] && !isSpare(opener) && canFollow(wait, opener));
}

// `warm ?? (await createLocalAudioTrack())`, where the microphone is usually open already.
function isSpare(opener: Node): boolean {
  const value = outerExpression(opener);
  const wait = parentOf(value);
  const operand = wait?.type === "AwaitExpression" ? outerExpression(wait) : value;
  const parent = parentOf(operand);
  return parent?.type === "LogicalExpression" && parent.operator !== "&&" && parent.right === operand;
}

// The `await`, `return` or arrow function that waits for the promise of this call.
function waitOf(call: Node): Node | null {
  let value = outerExpression(call);
  for (let parent = parentOf(value); parent !== null; parent = parentOf(value)) {
    if (parent.type === "AwaitExpression" || parent.type === "ReturnStatement" || isFunction(parent)) return parent;
    const next = parent.type === "ChainExpression" ? parent : (settled(value, parent) ?? joined(parent));
    if (next === null) return null;
    value = outerExpression(next);
  }
  return null;
}

// The call of `promise.catch(...)`.
function settled(promise: Node, member: Node): Node | null {
  if (member.type !== "MemberExpression" || member.object !== promise || !SETTLES.has(getPropertyName(member))) return null;
  const callee = outerExpression(member);
  const call = parentOf(callee);
  return call?.type === "CallExpression" && call.callee === callee ? call : null;
}

// The call of `Promise.all([...])`.
function joined(list: Node): Node | null {
  const call = list.type === "ArrayExpression" ? parentOf(list) : null;
  return call?.type === "CallExpression" && call.callee.type === "MemberExpression" && WAITS_FOR_ALL.has(getPropertyName(call.callee)) ? call : null;
}

// Whether the function can go on from `step` to `later`, which comes after it in the file.
function canFollow(step: Node, later: Node): boolean {
  let child = step;
  for (let parent = parentOf(child); parent !== null; parent = parentOf(child)) {
    if (contains(parent, later)) return !isOtherBranch(parent, child);
    if (unconditionallyTerminates(parent)) return false;
    child = parent;
  }
  return false;
}

function isOtherBranch(parent: Node, child: Node): boolean {
  if (parent.type === "IfStatement" || parent.type === "ConditionalExpression") return parent.test !== child;
  return parent.type === "SwitchStatement" || (parent.type === "TryStatement" && parent.finalizer === null);
}
