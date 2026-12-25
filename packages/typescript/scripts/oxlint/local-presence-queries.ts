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

const TYPE_WRAPPERS: ReadonlySet<string> =
  new Set(["TSAsExpression", "TSNonNullExpression", "TSSatisfiesExpression", "TSTypeAssertion", "ChainExpression"]);

type Access = { readonly kind: "index" | "name"; readonly node: Node } | null;

/** A named member of the found element is read. `getAllBy*` first has to pick one element, by index or `.at()`. */
function readsFromResult(query: Node): boolean {
  let callee = query;
  while (callee.parent?.type === "MemberExpression" && callee.parent.property === callee) callee = callee.parent;
  const call = callee.parent;
  if (call?.type !== "CallExpression" || call.callee !== callee || query.type !== "Identifier") return false;
  let access = nextAccess(call);
  if (query.name.includes("AllBy")) access = access?.kind === "index" ? nextAccess(access.node) : null;
  return access?.kind === "name";
}

function nextAccess(value: Node): Access {
  let result = value;
  while (TYPE_WRAPPERS.has(result.parent?.type ?? "")) result = result.parent!;
  const member = result.parent;
  if (member?.type !== "MemberExpression" || member.object !== result) return null;
  if (member.computed) return { kind: member.property.type === "Literal" && typeof member.property.value === "string" ? "name" : "index", node: member };
  const at = member.parent;
  return member.property.type === "Identifier" && member.property.name === "at" && at.type === "CallExpression" && at.callee === member
    ? { kind: "index", node: at }
    : { kind: "name", node: member };
}
