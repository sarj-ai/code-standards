/**
 * @fileoverview no-server-data-in-effect — an effect that reads server data into state rebuilds a query by hand.
 */

import { defineRule, type ESTree, type SourceCode } from "../types.js";
import { docsUrl } from "../utils/docs-url.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { canUseQuery, readName, ServerReadTrace, type StoredRead } from "./_server-reads.js";
import { inspectFunction } from "./no-manual-async-state-triplet.js";

const NAME = "no-server-data-in-effect";

/** The read of this effect that a query can replace, unless another rule reports the effect. */
export function queryableRead(source: SourceCode, effect: ESTree.CallExpression): StoredRead | null {
  const owner = enclosingFunction(effect);
  const [stored] = new ServerReadTrace(source, owner, effect, null).follow([effect.arguments[0]]);
  let triplet = false;
  if (stored !== undefined && owner !== null) inspectFunction(owner, (target) => { triplet ||= target === effect; });
  return stored === undefined || triplet ? null : stored;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Load server data with a query or in the server component, not in an effect that puts it into state.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      useQuery:
        "This effect puts the answer of `{{read}}` into state. Use `useQuery`, which drops old answers, retries and caches, and pass its `signal` to the read if it takes one. Or load the data in the server component.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        return /\buse(?:Layout)?Effect\b/u.test(text) && /\buse(?:State|Reducer)\b/u.test(text) && canUseQuery(context);
      },
      CallExpression(node): void {
        const { sourceCode } = context;
        if (!["useEffect", "useLayoutEffect"].some((hook) => reactHook(sourceCode, node.callee, hook))) return;
        const stored = queryableRead(sourceCode, node);
        if (stored !== null) context.report({ node: node.callee, messageId: "useQuery", data: { read: readName(stored.read) } });
      },
    };
  },
});
