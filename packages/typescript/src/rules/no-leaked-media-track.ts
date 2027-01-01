/**
 * @fileoverview no-leaked-media-track — report a `publishTrack(track)` that can fail while the function that opened the
 * microphone or camera is the only one that can stop it.
 *
 * `publishTrack` rejects when the call ends while it is publishing, or when the token may not publish. The error leaves
 * the function, and the browser goes on recording.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { awaitOf, isHandled } from "./_failing-step.js";
import { liveKitExport } from "./_live-kit-export.js";

const NAME = "no-leaked-media-track";
const TRACK_FACTORIES: ReadonlySet<string | null> = new Set(["createLocalAudioTrack", "createLocalVideoTrack"]);
/** Whoever reads one of these can stop the recording. */
const HANDLES: ReadonlySet<string | null> = new Set(["mediaStream", "mediaStreamTrack"]);

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Stop a microphone or camera track when publishing it fails", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noLeakedMediaTrack:
        "If this fails, for example because the call ends while it is publishing, `{{track}}` keeps recording and no other code can stop it. Store `{{track}}` where the clean-up code finds it before this step, or call `{{track}}.stop()` in a `catch` and throw the error again.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        const file = { filename: context.filename, cwd: context.cwd };
        const { text } = context.sourceCode;
        if (!text.includes("livekit-client") || isTestFile(file) || isGeneratedFile(file, text)) return false;
      },
      VariableDeclarator(node): void {
        if (node.id.type !== "Identifier" || !opensTrack(context.sourceCode, node.init)) return;
        const step = unguardedPublish(node, context.sourceCode);
        if (step !== null) context.report({ node: step, messageId: "noLeakedMediaTrack", data: { track: node.id.name } });
      },
    };
  },
});

function opensTrack(source: SourceCode, init: Node | null): boolean {
  const value = init === null ? null : unwrapExpression(init);
  const call = value?.type === "AwaitExpression" ? unwrapExpression(value.argument) : null;
  return call?.type === "CallExpression" && TRACK_FACTORIES.has(liveKitExport(source, call.callee));
}

// The first awaited `publishTrack(track)` that can throw out of the function while nothing else can stop the recording.
function unguardedPublish(declaration: ESTree.VariableDeclarator, source: SourceCode): Node | null {
  const owner = enclosingFunction(declaration);
  if (owner === null) return null;
  const references = source.getDeclaredVariables(declaration)[0]?.references ?? [];
  const mentions = references.filter((reference) => reference.init !== true).map(({ identifier }) => identifier);
  const shared = Math.min(...mentions.map((mention) => sharedFrom(mention, owner)));
  for (const mention of mentions) {
    const step = enclosingFunction(mention) === owner ? awaitedPublish(mention) : null;
    if (step !== null && step.range[1] <= shared && !isHandled(step, mentions)) return step;
  }
  return null;
}

// Where other code can first stop the recording. A function declaration is there from the start of its block.
function sharedFrom(mention: Node, owner: Node): number {
  const user = enclosingFunction(mention);
  if (user !== owner) return user?.type === "FunctionDeclaration" ? 0 : mention.range[0];
  const value = outerExpression(mention);
  const member = parentOf(value);
  const isRead = member?.type === "MemberExpression" && member.object === value && !HANDLES.has(getPropertyName(member));
  return isRead || awaitedPublish(mention) !== null ? Infinity : mention.range[0];
}

function awaitedPublish(track: Node): ESTree.AwaitExpression | null {
  const value = outerExpression(track);
  const call = parentOf(value);
  const isPublish = call?.type === "CallExpression" && call.arguments[0] === value &&
    call.callee.type === "MemberExpression" && getPropertyName(call.callee) === "publishTrack";
  return isPublish ? awaitOf(call) : null;
}
