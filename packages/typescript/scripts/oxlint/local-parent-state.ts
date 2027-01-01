import type { CreateRule } from "@oxlint/plugins";

import type { ESTree, Node, SourceCode } from "../../src/types.js";
import { unwrapExpression } from "../../src/utils/ast.js";
import { importSpecifierName } from "../../src/utils/import-specifier-name.js";
import { reactHook } from "../../src/utils/react-prop-bindings.js";
import { findVariable, getPropertyName } from "../../src/utils/static-string.js";

interface Descriptor {
  readonly node: Node;
  readonly messageId: string;
  readonly data: Readonly<Record<string, string>>;
}

const LOCAL_STATE_HOOKS = ["useActionState", "useOptimistic", "useReducer", "useTransition"] as const;
const CALLBACK_METHOD = /^(?:(?:on|set|handle)[A-Z]|(?:apply|call|current)$)/u;

/**
 * Upstream treats every hook value except `useState` and `useReducer` as data the parent can fetch, so it asks to
 * load an optimistic value or a React Hook Form form in the parent. The component owns those values, as it owns
 * `useState`: report them as live state.
 */
export function localParentData(data: CreateRule): CreateRule {
  return {
    ...data,
    create: (context) =>
      data.create(interceptCallbacks(context, (descriptor) => {
        const { local, external } = passedNames(context.sourceCode, descriptor);
        if (local.length === 0) context.report(descriptor);
        else if (external.length > 0) context.report(withNames(descriptor, "data", external));
      })),
  };
}

/** Adds the local state that `localParentData` leaves out, for calls upstream does not already report. */
export function localParentLiveState(live: CreateRule, data: CreateRule): CreateRule {
  return {
    ...live,
    create(context) {
      const reported = new Set<Node>();
      const checkLive = live.create(interceptCallbacks(context, (descriptor) => {
        reported.add(descriptor.node);
        context.report(descriptor);
      })).CallExpression;
      const checkData = data.create(interceptCallbacks(context, (descriptor) => {
        const { local } = passedNames(context.sourceCode, descriptor);
        if (local.length === 0 || reported.has(descriptor.node)) return;
        context.report({
          ...withNames(descriptor, "state", local),
          messageId: descriptor.messageId.replace("PassingData", "PassingLiveState"),
        });
      })).CallExpression;
      return {
        CallExpression(node) {
          checkLive?.(node);
          checkData?.(node);
        },
      };
    },
  };
}

type Context = Parameters<CreateRule["create"]>[0];

export function intercept(context: Context, report: (descriptor: Descriptor) => void): Context {
  // `context.report` is frozen, so forward reads from an empty target instead of proxying the context itself.
  return new Proxy({}, {
    get: (_, key) => key === "report" ? report : Reflect.get(context, key, context) as unknown,
  }) as Context;
}

/**
 * Upstream also reports methods of a prop value, such as `rows.indexOf(id)` or `map.extend(ids)`. Skip them unless the
 * name marks a callback. This misses callbacks with other names, such as `actions.save(row)`.
 */
function interceptCallbacks(context: Context, report: (descriptor: Descriptor) => void): Context {
  return intercept(context, (descriptor) => {
    if (callsCallback(descriptor.node)) report(descriptor);
  });
}

function callsCallback(node: Node): boolean {
  if (node.type !== "CallExpression") return true;
  const callee = unwrapExpression(node.callee);
  if (callee.type !== "MemberExpression") return true;
  const receiver = unwrapExpression(callee.object);
  if (receiver.type === "Identifier" && receiver.name === "props") return true;
  const method = getPropertyName(callee);
  return method === null || CALLBACK_METHOD.test(method);
}

function withNames(descriptor: Descriptor, key: string, names: readonly string[]): Descriptor {
  return { ...descriptor, data: { ...descriptor.data, [key]: names.map((name) => `\`${name}\``).join(" and ") } };
}

function passedNames(source: SourceCode, { node, data }: Descriptor) {
  const names = [...data["data"]!.matchAll(/`([^`]+)`/gu)].map((match) => match[1]!);
  const local = new Set(names.filter((name) => isLocalState(source, node, name)));
  return { local: [...local], external: names.filter((name) => !local.has(name)) };
}

function isLocalState(source: SourceCode, node: Node, name: string): boolean {
  const definitions = findVariable(source.getScope(node), name)?.defs ?? [];
  const declarator = definitions[0]?.node;
  if (definitions.length !== 1 || declarator?.type !== "VariableDeclarator" || declarator.init == null) return false;
  const init = unwrapExpression(declarator.init);
  return init.type === "CallExpression" &&
    (LOCAL_STATE_HOOKS.some((hook) => reactHook(source, init.callee, hook)) || isUseForm(source, init.callee));
}

function isUseForm(source: SourceCode, input: ESTree.Expression): boolean {
  const callee = unwrapExpression(input);
  if (callee.type !== "Identifier") return false;
  const definition = findVariable(source.getScope(callee), callee.name)?.defs[0];
  return definition?.type === "ImportBinding" && definition.parent?.type === "ImportDeclaration" &&
    definition.parent.source.value === "react-hook-form" && definition.node.type === "ImportSpecifier" &&
    importSpecifierName(definition.node) === "useForm";
}
