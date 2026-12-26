/**
 * @fileoverview prefer-await-using — Declare a disposable resource with `await using` or `using` instead of closing it in `finally`.
 *
 * Typed: only a type with `Symbol.asyncDispose` or `Symbol.dispose` proves that the
 * declaration would close the resource, so without tsrs types the rule reports nothing.
 */

import { defineRule, type ESTree, type Node, type SourceCode } from "../types.js";
import { forEachAstChild, parentOf, unwrapExpression } from "../utils/ast.js";
import { declarationNode, type NativeTypes, nativeTypes, type TsNode } from "../utils/checked-native-source.js";
import { docsUrl } from "../utils/docs-url.js";
import { isFrontendSource } from "../utils/is-frontend-source.js";
import { isGeneratedFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";
import { type TsrsServices, tsrsServices } from "../utils/tsrs-services.js";

const NAME = "prefer-await-using";
const CLOSERS: ReadonlySet<string> = new Set(["close", "destroy", "dispose", "kill", "release", "terminate"]);

interface ManualClose {
  readonly awaited: boolean;
  readonly closer: string;
  readonly resource: string;
  readonly node: ESTree.TryStatement;
  readonly binding: ESTree.BindingIdentifier;
  readonly call: ESTree.CallExpression;
}

function manualClose(node: ESTree.TryStatement, keys: SourceCode["visitorKeys"]): ManualClose | null {
  if (node.finalizer === null || node.handler !== null) return null;
  const close = onlyClose(node.finalizer);
  const scope = parentOf(node);
  if (close === null || (scope?.type !== "BlockStatement" && scope?.type !== "Program")) return null;
  // Statements after the `try` run with the resource closed; a declaration would keep it open for them.
  if (scope.body.at(-1) !== node) return null;
  const binding = openedBefore(scope.body, close.resource, keys);
  return binding === null ? null : { ...close, node, binding };
}

/** The name in a cleanup block that only runs `[await] name.close()`. */
function onlyClose(block: ESTree.BlockStatement): Pick<ManualClose, "awaited" | "call" | "closer" | "resource"> | null {
  const [statement, ...rest] = block.body;
  if (statement?.type !== "ExpressionStatement" || rest.length > 0) return null;
  const expression = unwrapExpression(statement.expression);
  const awaited = expression.type === "AwaitExpression";
  const closing = unwrapExpression(awaited ? expression.argument : expression);
  const call = closing.type === "ChainExpression" ? unwrapExpression(closing.expression) : closing;
  if (call.type !== "CallExpression" || call.arguments.length > 0) return null;
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression") return null;
  const owner = unwrapExpression(callee.object);
  const closer = getPropertyName(callee);
  return owner.type === "Identifier" && closer !== null && CLOSERS.has(closer) ? { awaited, call, closer, resource: owner.name } : null;
}

/** The `const` that opens the resource in the statements before its `try`. */
function openedBefore(statements: readonly Node[], resource: string, keys: SourceCode["visitorKeys"]): ESTree.BindingIdentifier | null {
  for (const [index, statement] of statements.entries()) {
    if (statement.type !== "VariableDeclaration" || statement.kind !== "const" || statement.declare) continue;
    for (const { id, init } of statement.declarations) {
      if (id.type !== "Identifier" || id.name !== resource || init === null) continue;
      const opened = unwrapExpression(init);
      // Another name for a resource leaves its lifetime with the first owner.
      return opened.type === "Identifier" || opened.type === "MemberExpression" ||
        statements.slice(index + 1, statements.length - 1).some((later) => canExit(later, keys)) ? null : id;
    }
  }
  return null;
}

/** Whether a statement can leave the block, perhaps after it handed the open resource to someone else. */
function canExit(statement: Node, keys: SourceCode["visitorKeys"]): boolean {
  if (statement.type === "ReturnStatement" || statement.type === "BreakStatement" || statement.type === "ContinueStatement") return true;
  if (statement.type === "FunctionDeclaration" || statement.type === "FunctionExpression" || statement.type === "ArrowFunctionExpression") return false;
  return forEachAstChild(statement, keys, (child) => canExit(child, keys));
}

/** Whether the binding's type always has the disposer that does the work of its cleanup call. */
function isDisposable(native: NativeTypes, { awaited, binding, call }: ManualClose): boolean {
  const node = native.node(binding);
  const callNode = native.node(call);
  if (node === undefined || callNode === undefined) return false;
  const { checker, sync } = native;
  // `await server.close()` waits for nothing when `close` returns no promise; the disposer would wait.
  if (awaited && checker.getPropertyOfType(checker.getNonNullableType(checker.getTypeAtLocation(callNode)), "then") === undefined) return false;
  const disposer = awaited ? "asyncDispose" : "dispose";
  return checker.getPropertiesOfType(checker.getNonNullableType(checker.getTypeAtLocation(node))).some((property) =>
    // The internal name of a unique symbol holds its variable name, so the declaration must name the global `Symbol`.
    property.name.includes(`@${disposer}@`) && (property.flags & sync.SymbolFlags.Optional) === 0 &&
    property.declarations.some((handle) => namesGlobalSymbol(declarationNode(native, handle), disposer)));
}

function namesGlobalSymbol(declaration: TsNode | undefined, disposer: string): boolean {
  const name = declaration === undefined ? undefined : (declaration as { readonly name?: TsNode }).name;
  return name?.getText() === `[Symbol.${disposer}]`;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: { description: "Declare a disposable resource with `await using` or `using` instead of closing it in `finally`.", url: docsUrl(NAME) },
    schema: [],
    messages: {
      preferUsing:
        "Declare `{{resource}}` with `{{keyword}}` and drop this try/finally. If the work and `{{closer}}()` both fail, the error from `{{closer}}()` replaces the one that explains the failure; `{{keyword}}` keeps both.",
    },
  },
  createOnce(context) {
    let tsrs: TsrsServices | null = null;
    let candidates: ManualClose[] = [];
    return {
      before() {
        candidates = [];
        if (isGeneratedFile({ filename: context.filename, cwd: context.cwd }, context.sourceCode.text) || isFrontendSource(context)) return false;
        tsrs = tsrsServices(context);
        return tsrs !== null;
      },
      TryStatement(node) {
        const candidate = manualClose(node, context.sourceCode.visitorKeys);
        if (candidate !== null) candidates.push(candidate);
      },
      "Program:exit"() {
        if (candidates.length === 0) return;
        const proven = tsrs?.run((file) => candidates.filter((candidate) => isDisposable(nativeTypes(file), candidate))) ?? [];
        for (const { awaited, closer, node, resource } of proven) {
          context.report({ node, messageId: "preferUsing", data: { closer, keyword: awaited ? "await using" : "using", resource } });
        }
      },
    };
  },
});
