/**
 * @fileoverview no-silent-call-room-failure — report a `<LiveKitRoom audio>` that tells nobody when the microphone is refused.
 *
 * LiveKit still joins the room then. `onConnected` runs, `onDisconnected` does not, and the error is only logged.
 */

import { defineRule, type ESTree } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { importedComponent } from "../utils/jsx-accessibility.js";
import { isProductCode } from "./_server-reads.js";
import { effectiveAttribute, mayHaveBooleanAttribute } from "./_web-jsx.js";

const NAME = "no-silent-call-room-failure";
const DEVICES: ReadonlyMap<string, string> = new Map([
  ["audio", "microphone"],
  ["video", "camera"],
  ["screen", "screen share"],
]);
// With one of these the page hears of the failure, or somebody else owns the room.
const HANDLING: readonly string[] = ["onError", "onMediaDeviceFailure", "room", "simulateParticipants"];
// Other ways to notice a refused device: before the call, from the room or from the participant.
const NOTICES_ELSEWHERE = /\b(?:createLocal(?:Audio|Screen|Video)?Tracks?|getUserMedia|MediaDevicesError|last(?:Camera|Microphone)Error|mediaDevicesError|permissions\.query|PreJoin)\b/u;

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Tell the caller when a LiveKit room cannot use the microphone", url: docsUrl(NAME) },
    schema: [],
    messages: {
      noSilentCallRoomFailure:
        "When the browser refuses the {{device}}, this room connects anyway and only logs the error, so the user is not told why the other side gets nothing. Pass `onError` and show the first error it gets. Keep the function the same between renders, for example with `useCallback`: after a failed connection, a new one makes `LiveKitRoom` try again.",
    },
  },
  createOnce(context) {
    return {
      before(): boolean | void {
        const { text } = context.sourceCode;
        if (!text.includes("@livekit/components-react") || NOTICES_ELSEWHERE.test(text) || !isProductCode(context)) return false;
      },
      JSXOpeningElement(node): void {
        const component = importedComponent(node.name, context.sourceCode);
        if (component?.module !== "@livekit/components-react" || component.export !== "LiveKitRoom") return;
        const device = requestedDevice(node);
        if (device === undefined || effectiveAttribute(node, HANDLING) !== undefined || isNeverConnected(node)) return;
        context.report({ node: node.name, messageId: "noSilentCallRoomFailure", data: { device } });
      },
    };
  },
});

function requestedDevice(node: ESTree.JSXOpeningElement): string | undefined {
  return [...DEVICES].find(([attribute]) => mayHaveBooleanAttribute(node, [attribute]))?.[1];
}

function isNeverConnected(node: ESTree.JSXOpeningElement): boolean {
  return effectiveAttribute(node, ["connect"]) !== undefined && !mayHaveBooleanAttribute(node, ["connect"]);
}
