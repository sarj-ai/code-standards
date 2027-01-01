/** @fileoverview require-pg-client-error-listener — report node-postgres pools whose checked-out clients have no `error` listener. */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, isFunction, parentOf, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { importSpecifierName } from "../utils/import-specifier-name.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { calleeName, classBodyOf, fieldTypeOf, typeOfVariable, variableOf } from "../utils/sql-transaction.js";
import { getPropertyName, staticString } from "../utils/static-string.js";

const NAME = "require-pg-client-error-listener";
const LISTEN: ReadonlySet<string | null> = new Set(["addListener", "on"]);
/** Pool events that hand over a client before the caller gets it. */
const HANDS_OVER_CLIENT: ReadonlySet<string | null> = new Set(["acquire", "connect"]);

type PoolCreation = ESTree.NewExpression;

export default defineRule({
  meta: {
    type: "problem",
    docs: { description: "Listen for errors on the clients that a node-postgres pool hands out.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      missingListener:
        "`pool.on(\"error\")` covers idle clients only. If the connection of a client from `connect()` drops, its unhandled `error` event ends the process. Add a listener to each client in `pool.on(\"acquire\", …)` and remove it in `pool.on(\"release\", …)`.",
    },
  },
  createOnce(context) {
    /** The ways this file writes the `Pool` class, such as `Pool` or `pg.Pool`. */
    const poolNames = new Set<string>();
    const creations: PoolCreation[] = [];
    const calls: { readonly method: string; readonly node: ESTree.CallExpression; readonly receiver: Node }[] = [];
    /** What plain function calls receive. A pool among them may get its listeners there. */
    const helperArguments: Node[] = [];
    return {
      before() {
        poolNames.clear();
        helperArguments.length = 0;
        creations.length = 0;
        calls.length = 0;
        const path = { filename: context.filename, cwd: context.cwd };
        const { text } = context.sourceCode;
        return /["']pg["']/u.test(text) && !isTestFile(path, ["fixtureTree"]) && !isGeneratedFile(path, text);
      },
      ImportDeclaration(node) {
        if (node.source.value !== "pg") return;
        for (const specifier of node.specifiers) {
          if (specifier.type !== "ImportSpecifier") poolNames.add(`${specifier.local.name}.Pool`);
          else if (importSpecifierName(specifier) === "Pool") poolNames.add(specifier.local.name);
        }
      },
      VariableDeclarator({ id, init }) {
        if (id.type !== "ObjectPattern" || init?.type !== "Identifier" || !poolNames.has(`${init.name}.Pool`)) return;
        for (const property of id.properties) {
          if (property.type === "Property" && getPropertyName(property) === "Pool" && property.value.type === "Identifier") poolNames.add(property.value.name);
        }
      },
      NewExpression(node) {
        if (poolNames.has(context.sourceCode.getText(node.callee)) && !isShadowed(node.callee, context.sourceCode)) creations.push(node);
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
        if (creations.length === 0) return;
        const source = context.sourceCode;
        const pools = calls.map((call) => ({ ...call, pool: poolOf(call.receiver, creations, poolNames, source) }));
        if (pools.some(({ method, node, pool }) => LISTEN.has(method) && watchesClients(node, pool !== null, source))) return;
        const checkouts = pools.filter(({ method }) => method === "connect").map(({ pool }) => pool);
        const watched = new Set(helperArguments.map((argument) => poolOf(argument, creations, poolNames, source)));
        for (const creation of creations) {
          if (watched.has(creation) || creation.arguments.some((options) => hasConnectHook(options, source))) continue;
          if (checkouts.includes(creation) || checkouts.includes("unknown")) context.report({ node: creation, messageId: "missingListener" });
        }
      },
    };
  },
});

/** A listener for a client's errors, or a pool listener that may add one elsewhere. */
function watchesClients(call: ESTree.CallExpression, onPool: boolean, source: SourceCode): boolean {
  const [event, listener] = call.arguments;
  const name = staticString(event);
  if (!onPool) return name === "error";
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
    (node.type === "CallExpression" && node.arguments.some(isClient)) || forEachAstChild(node, source.visitorKeys, handsOver);
  return handler.body !== null && handsOver(handler.body);
}

/** The pool behind a receiver: where it is made, `unknown` when only its type says that it is one, or null. */
function poolOf(receiver: Node, creations: readonly PoolCreation[], poolNames: ReadonlySet<string>, source: SourceCode): PoolCreation | "unknown" | null {
  const made = creations.find((creation) => isHeldBy(creation, receiver, source));
  if (made !== undefined) return made;
  const name = variableOf(receiver, source)?.defs[0]?.name;
  const type = name === undefined ? fieldTypeOf(receiver, source) : typeOfVariable(name, source);
  return type.replace(/^:/u, "").split("|").some((member) => poolNames.has(member.trim())) ? "unknown" : null;
}

/** `pool = new Pool()` as a declaration, a class field or an assignment. */
function isHeldBy(creation: PoolCreation, receiver: Node, source: SourceCode): boolean {
  const owner = parentOf(creation);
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
