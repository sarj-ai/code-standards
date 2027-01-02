/**
 * @fileoverview no-missed-agent-departure — report a LiveKit voice call that only ends when the room closes.
 *
 * An agent that crashes or leaves does not close the room. LiveKit then sends `ParticipantDisconnected`, and `Disconnected` never comes.
 */

import { defineRule, type ESTree } from "../types.js";
import { unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { getPropertyName } from "../utils/static-string.js";
import { isProductCode } from "./_server-reads.js";

const NAME = "no-missed-agent-departure";
const LISTENS: ReadonlySet<string> = new Set(["addListener", "on", "once"]);
const OPENS_MICROPHONE = /\b(?:createLocal(?:Audio)?Tracks?|publishTrack|setMicrophoneEnabled)\b/u;
// The components of `@livekit/components-react` follow the agent themselves, and meeting pages are built with them.
const COMPONENTS = "@livekit/components-";
// Ways to learn that the other side is gone. `remoteParticipants.size > 0` only asks whether it has come.
const NOTICES_DEPARTURE =
  /\b(?:[Pp]articipantDisconnected|numParticipants)\b|\bremoteParticipants\.(?:has\(|size\s*(?:={2,3}|<))|![\w.?]*\bremoteParticipants\.size\b/u;
const TRACK_ENDS: ReadonlySet<string> = new Set(["TrackUnpublished", "trackUnpublished", "TrackUnsubscribed", "trackUnsubscribed"]);

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "End a LiveKit voice call when the agent is gone, not only when the room closes", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noMissedAgentDeparture:
        "When the agent crashes or leaves, the room stays open and this event does not come, so the user keeps talking to nobody with the microphone on. Also listen for `RoomEvent.ParticipantDisconnected`. Wait about three seconds there, then hang up if the agent is still missing from `remoteParticipants`. If the room is reconnecting, check again later, because LiveKit sends the same event while the user's own connection recovers.",
    },
  },
  createOnce(context) {
    let endings: { readonly event: ESTree.Node; readonly listener: string }[] = [];
    let recoveries: Set<string> = new Set();
    let isNoticed = false;
    return {
      before(): boolean | void {
        endings = [];
        recoveries = new Set();
        isNoticed = false;
        const { text } = context.sourceCode;
        if (!text.includes("livekit-client") || text.includes(COMPONENTS) || !OPENS_MICROPHONE.test(text) || NOTICES_DEPARTURE.test(text) || !isProductCode(context)) return false;
      },
      CallExpression(node): void {
        const [event, listener] = node.arguments;
        const callee = unwrapExpression(node.callee);
        if (event === undefined || listener === undefined || callee.type !== "MemberExpression" || !LISTENS.has(getPropertyName(callee) ?? "")) return;
        const name = roomEvent(event);
        const code = context.sourceCode.getText(listener);
        if (name === "Disconnected" || name === "disconnected") endings.push({ event, listener: code });
        else if (name === "Reconnected" || name === "reconnected") recoveries.add(code);
        // A listener that only takes the sound off the page does not end the call.
        else if (name !== null && TRACK_ENDS.has(name) && !/\b(?:onDetach|detach)\b/u.test(code)) isNoticed = true;
      },
      "Program:exit"(): void {
        if (isNoticed) return;
        // What also runs when the connection is back, such as stopping a timer, does not end the call.
        for (const { event, listener } of endings) if (!recoveries.has(listener)) context.report({ node: event, messageId: "noMissedAgentDeparture" });
      },
    };
  },
});

// The event of `RoomEvent.Disconnected`, `livekit.RoomEvent.Disconnected` or `"disconnected"`.
function roomEvent(input: ESTree.Node): string | null {
  const event = unwrapExpression(input);
  if (event.type === "Literal") return typeof event.value === "string" ? event.value : null;
  if (event.type !== "MemberExpression") return null;
  const owner = unwrapExpression(event.object);
  const ownerName = owner.type === "Identifier" ? owner.name : owner.type === "MemberExpression" ? getPropertyName(owner) : null;
  return ownerName === "RoomEvent" ? getPropertyName(event) : null;
}
