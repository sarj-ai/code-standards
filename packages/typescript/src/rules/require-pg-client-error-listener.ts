/** @fileoverview require-pg-client-error-listener — report node-postgres pools whose checked-out clients and standalone clients have no `error` listener. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, isFunction, outerExpression, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { calleeName, classBodyOf, fieldTypeOf, typeOfVariable, variableOf } from "../utils/sql-transaction.js";
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "require-pg-client-error-listener";
const LISTEN: ReadonlySet<string | null> = new Set(["addListener", "on"]);
/** Pool events that hand over a client before the caller gets it. */
const HANDS_OVER_CLIENT: ReadonlySet<string | null> = new Set(["acquire", "connect"]);

type InstanceCreation = ESTree.NewExpression;
interface MethodCall {
  readonly method: string;
  readonly node: ESTree.CallExpression;
  readonly receiver: Node;
}

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Listen for errors on standalone node-postgres clients and on clients that a pool hands out.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      missingListener:
        "`pool.on(\"error\")` covers idle clients only. If the connection of a client from `connect()` drops, its unhandled `error` event ends the process. Add a listener to each client in `pool.on(\"acquire\", …)` and remove it in `pool.on(\"release\", …)`.",
      missingClientListener:
        "A standalone `pg` `Client` without an `error` listener ends the process if the server terminates or drops the connection, even when queries are inside `try`/`catch`. Attach `client.on(\"error\", …)` before calling `connect()`.",
    },
  },
  createOnce(context) {
    /** The ways this file writes the `Pool` and `Client` classes, such as `Pool`, `Client`, or `pg.Client`. */
    const poolNames = new Set<string>();
    const clientNames = new Set<string>();
    const poolCreations: InstanceCreation[] = [];
    const clientCreations: InstanceCreation[] = [];
    const calls: MethodCall[] = [];
    /** What plain function calls receive. A pool or client among them may get its listeners there. */
    const helperArguments: Node[] = [];
    return {
      before() {
        poolNames.clear();
        clientNames.clear();
        helperArguments.length = 0;
        poolCreations.length = 0;
        clientCreations.length = 0;
        calls.length = 0;
        const path = { filename: context.filename, cwd: context.cwd };
        const { text } = context.sourceCode;
        return /["']pg["']/u.test(text) && !isTestFile(path, ["fixtureTree"]) && !isGeneratedFile(path, text);
      },
      ImportDeclaration(node) {
        if (node.source.value !== "pg") return;
        for (const specifier of node.specifiers) {
          if (specifier.type !== "ImportSpecifier") {
            poolNames.add(`${specifier.local.name}.Pool`);
            clientNames.add(`${specifier.local.name}.Client`);
          } else {
            const imported = importSpecifierName(specifier);
            if (imported === "Pool") poolNames.add(specifier.local.name);
            else if (imported === "Client") clientNames.add(specifier.local.name);
          }
        }
      },
      VariableDeclarator({ id, init }) {
        if (
          id.type !== "ObjectPattern"
          || init?.type !== "Identifier"
          || (!poolNames.has(`${init.name}.Pool`) && !clientNames.has(`${init.name}.Client`))
        ) return;
        for (const property of id.properties) {
          if (property.type !== "Property" || property.value.type !== "Identifier") continue;
          const propName = getPropertyName(property);
          if (propName === "Pool") poolNames.add(property.value.name);
          else if (propName === "Client") clientNames.add(property.value.name);
        }
      },
      NewExpression(node) {
        if (isShadowed(node.callee, context.sourceCode)) return;
        const calleeText = context.sourceCode.getText(node.callee);
        if (poolNames.has(calleeText)) poolCreations.push(node);
        else if (clientNames.has(calleeText)) clientCreations.push(node);
      },
      CallExpression(node) {
        const callee = unwrapExpression(node.callee);
        if (callee.type === "Identifier") helperArguments.push(...node.arguments);
        const method = calleeName(node);
        if (callee.type === "MemberExpression" && method !== null && (method === "connect" || LISTEN.has(method))) {
          calls.push({ method, node, receiver: unwrapExpression(callee.object) });
        }
      },
      "Program:exit"() {
        const source = context.sourceCode;
        const poolCallbackParams = poolEventClientVariables(poolCreations, poolNames, calls, source);
        for (const node of unwatchedPools(poolCreations, poolNames, clientCreations, clientNames, calls, helperArguments, source)) {
          context.report({ node, messageId: "missingListener" });
        }
        for (const node of unwatchedClients(clientCreations, clientNames, calls, helperArguments, poolCallbackParams, source)) {
          context.report({ node, messageId: "missingClientListener" });
        }
      },
    };
  },
});

function poolEventClientVariables(
  poolCreations: readonly InstanceCreation[],
  poolNames: ReadonlySet<string>,
  calls: readonly MethodCall[],
  source: SourceCode,
): ReadonlySet<object> {
  const variables = new Set<object>();
  for (const { method, node, receiver } of calls) {
    const listener = node.arguments[1];
    if (
      listener === undefined
      || !LISTEN.has(method)
      || !HANDS_OVER_CLIENT.has(staticString(node.arguments[0]))
      || instanceOf(receiver, poolCreations, poolNames, source) === null
    ) continue;
    addHandlerParamVariable(listener, variables, source);
  }
  for (const creation of poolCreations) {
    for (const options of creation.arguments) {
      if (options.type !== "ObjectExpression") continue;
      for (const property of options.properties) {
        if (property.type === "Property" && getPropertyName(property) === "onConnect") {
          addHandlerParamVariable(property.value, variables, source);
        }
      }
    }
  }
  return variables;
}

function addHandlerParamVariable(listener: Node, variables: Set<object>, source: SourceCode): void {
  const handler = unwrapExpression(listener);
  if (!isFunction(handler)) return;
  const [client] = handler.params;
  const variable = client?.type === "Identifier" ? variableOf(client, source) : null;
  if (variable !== null) variables.add(variable);
}

function unwatchedPools(
  creations: readonly InstanceCreation[],
  poolNames: ReadonlySet<string>,
  clientCreations: readonly InstanceCreation[],
  clientNames: ReadonlySet<string>,
  calls: readonly MethodCall[],
  helperArguments: readonly Node[],
  source: SourceCode,
): InstanceCreation[] {
  if (creations.length === 0) return [];
  const pools = calls.map((call) => ({
    ...call,
    pool: instanceOf(call.receiver, creations, poolNames, source),
    client: instanceOf(call.receiver, clientCreations, clientNames, source),
  }));
  const watchedByListener = pools.some(({ method, node, pool, client }) => {
    if (!LISTEN.has(method)) return false;
    const target = pool !== null ? "pool" : client !== null && client !== "unknown" ? "client" : "other";
    return watchesPoolClients(node, target, source);
  });
  if (watchedByListener) return [];
  const checkouts = new Set(pools.filter(({ method }) => method === "connect").map(({ pool }) => pool));
  const watched = new Set(helperArguments.map((argument) => instanceOf(argument, creations, poolNames, source)));
  const hasUnwatchedUnknownCheckout = checkouts.has("unknown") && !watched.has("unknown");
  return creations.filter((creation) =>
    !watched.has(creation)
    && !creation.arguments.some((options) => hasConnectHook(options, source))
    && (hasUnwatchedUnknownCheckout || checkouts.has(creation)));
}

function unwatchedClients(
  creations: readonly InstanceCreation[],
  clientNames: ReadonlySet<string>,
  calls: readonly MethodCall[],
  helperArguments: readonly Node[],
  poolCallbackParams: ReadonlySet<object>,
  source: SourceCode,
): InstanceCreation[] {
  if (creations.length === 0) return [];
  const clientCalls = calls.map((call) => {
    const receiverVar = variableOf(unwrapExpression(call.receiver), source);
    const client = receiverVar !== null && poolCallbackParams.has(receiverVar)
      ? null
      : instanceOf(call.receiver, creations, clientNames, source);
    return { ...call, client };
  });
  const listened = new Set(
    clientCalls
      .filter(({ method, node, client }) => client !== null && LISTEN.has(method) && staticString(node.arguments[0]) === "error")
      .map(({ client }) => client),
  );
  if (listened.has("unknown")) return [];
  const checkouts = new Set(clientCalls.filter(({ method }) => method === "connect").map(({ client }) => client));
  const watched = new Set(helperArguments.map((argument) => instanceOf(argument, creations, clientNames, source)));
  const hasUnwatchedUnknownCheckout = checkouts.has("unknown") && !watched.has("unknown");
  return creations.filter((creation) =>
    !listened.has(creation)
    && !watched.has(creation)
    && (hasUnwatchedUnknownCheckout || checkouts.has(creation)));
}

/** A listener for a checked-out client's errors, or a pool listener that may add one elsewhere. */
function watchesPoolClients(call: ESTree.CallExpression, target: "pool" | "client" | "other", source: SourceCode): boolean {
  const [event, listener] = call.arguments;
  const name = staticString(event);
  if (target !== "pool") return target === "other" && name === "error";
  return HANDS_OVER_CLIENT.has(name) && listener !== undefined && passesClientOn(listener, source);
}

/** `new Pool({ onConnect: watch })` */
function hasConnectHook(options: Node, source: SourceCode): boolean {
  return options.type === "ObjectExpression" && options.properties.some((property) =>
    property.type === "Property" && getPropertyName(property) === "onConnect" && passesClientOn(property.value, source));
}

/** A function defined elsewhere, or one that hands its client to another function. */
function passesClientOn(listener: Node, source: SourceCode): boolean {
  const handler = unwrapExpression(listener);
  if (!isFunction(handler)) return true;
  const [client] = handler.params;
  if (client?.type !== "Identifier") return false;
  const isClient = (node: Node): boolean => node.type === "Identifier" && node.name === client.name;
  const handsOver = (node: Node): boolean =>
    (node.type === "CallExpression" && (node.arguments.some(isClient) || listensForClientError(node, isClient)))
    || forEachAstChild(node, source.visitorKeys, handsOver);
  return handler.body !== null && handsOver(handler.body);
}

function listensForClientError(node: ESTree.CallExpression, isClient: (node: Node) => boolean): boolean {
  const callee = unwrapExpression(node.callee);
  const method = calleeName(node);
  return callee.type === "MemberExpression"
    && LISTEN.has(method)
    && isClient(unwrapExpression(callee.object))
    && staticString(node.arguments[0]) === "error";
}

/** The pool or client behind a receiver: where it is made, `unknown` when only its type says that it is one, or null. */
function instanceOf(receiver: Node, creations: readonly InstanceCreation[], names: ReadonlySet<string>, source: SourceCode): InstanceCreation | "unknown" | null {
  if (creations.length === 0) return null;
  const target = unwrapExpression(receiver);
  const made = creations.find((creation) => isHeldBy(creation, target, source));
  if (made !== undefined) return made;
  const name = variableOf(target, source)?.defs[0]?.name;
  const type = name === undefined ? fieldTypeOf(target, source) : typeOfVariable(name, source);
  return type.replace(/^:/u, "").split("|").some((member) => names.has(member.trim())) ? "unknown" : null;
}

/** `pool = new Pool()` or `client = new Client()` as a declaration, a class field or an assignment. */
function isHeldBy(creation: InstanceCreation, receiver: Node, source: SourceCode): boolean {
  if (receiver === creation) return true;
  const owner = parentOf(outerExpression(creation));
  const holder = owner?.type === "VariableDeclarator" ? owner.id : owner?.type === "AssignmentExpression" ? owner.left : null;
  const variable = variableOf(receiver, source);
  if (variable !== null) return holder !== null && variableOf(holder, source) === variable;
  if (receiver.type !== "MemberExpression" || receiver.object.type !== "ThisExpression" || classBodyOf(creation) !== classBodyOf(receiver)) return false;
  if (owner?.type === "PropertyDefinition") return source.getText(owner.key) === source.getText(receiver.property);
  return holder !== null && source.getText(holder) === source.getText(receiver);
}

function isShadowed(callee: Node, source: SourceCode): boolean {
  const root = callee.type === "MemberExpression" ? callee.object : callee;
  const scope = variableOf(root, source)?.scope.type;
  return scope !== undefined && scope !== "module" && scope !== "global";
}
