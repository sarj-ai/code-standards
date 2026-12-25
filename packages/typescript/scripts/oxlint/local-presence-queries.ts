import type { CreateRule } from "@oxlint/plugins";

import type { Node } from "../../src/types.js";
import { intercept } from "./local-parent-state.js";

/**
 * Upstream reports every `getBy*` under an absence assertion, also when the assertion is about something read from
 * the found element: `expect(getByRole("button").closest("[inert]")).toBeNull()`. That element must exist, so
 * `getBy*` is the right query there. Report an absence assertion only when it is about the query result itself.
 */
export function localPresenceQueries(rule: CreateRule): CreateRule {
  return {
    ...rule,
    create: (context) =>
      rule.create(intercept(context, (descriptor) => {
        if (descriptor.messageId !== "wrongAbsenceQuery" || !readsFromResult(descriptor.node)) context.report(descriptor);
      })),
  };
}

function readsFromResult(query: Node): boolean {
  let callee = query;
  while (callee.parent?.type === "MemberExpression" && callee.parent.property === callee) callee = callee.parent;
  const call = callee.parent;
  return call?.type === "CallExpression" && call.callee === callee &&
    call.parent.type === "MemberExpression" && call.parent.object === call;
}
