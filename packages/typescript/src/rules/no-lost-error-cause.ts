/**
 * @fileoverview no-lost-error-cause — report a catch that replaces the caught error with a new error and keeps nothing
 * of the original. A thrown built-in error belongs to `eslint-js/preserve-caught-error`. A refused `safeParse` of an
 * answer is the same flaw: the schema says why, and the thrown error drops it.
 */

import { defineRule, type ESTree, type Identifier, type Node, type SourceCode, type TsVariable, tsVariable } from "../types.js";
import { contains, forEachOwnAstChild, isFunction, outerExpression, parentOf, unconditionallyTerminates, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { calleeName } from "../utils/logging.js";
import { isGeneratedFile, isStoryFile, isTestFile } from "../utils/paths.js";
import { stableConstInitializer, stableValueBinding } from "../utils/stable-value-binding.js";
import { findVariable, getPropertyName, staticString } from "../utils/static-string.js";
import { refusedAnswer } from "./_refused-answer.js";

const NAME = "no-lost-error-cause";
const MAY_LOSE_A_CAUSE = /catch|safeParse/u;
const ERROR_NAME = /(?:Error|Exception)$/u;
/** These can be thrown but take no `cause`. */
const NO_CAUSE_NAME = /(?:DOMException|Redirect|Response)$/u;
const BUILT_IN_ERRORS: ReadonlySet<string> = new Set([
  "AggregateError",
  "Error",
  "EvalError",
  "RangeError",
  "ReferenceError",
  "SyntaxError",
  "TypeError",
  "URIError",
]);
const BODY_DECODERS: ReadonlySet<string> = new Set(["arrayBuffer", "blob", "bytes", "formData", "json", "text"]);
const TEXT_NAME = /(?:^String|[Mm]essage|[Tt]ext|^toString)$/u;
const TEST_NAME = /^(?:is|has)(?=\p{Lu})/u;
const COMPARISON = /^(?:[!=]==?|[<>]=?|in|instanceof)$/u;
const BRANCHES: ReadonlySet<string> = new Set(["IfStatement", "SwitchStatement"]);
const INTERRUPTION = /abort|timed?_?out|deadline|cancell?(?:ed|ing|ation)|(?<!dis|en)clos(?:ed|ing)|stopp(?:ed|ing)|dispos(?:ed|ing)|supersed/iu;
const PURE_CHECK = /^(?:safeP|p)arseAsync$/u;
/** Unpacking fails only for a malformed value, and `existsSync` never throws. */
const PURE_SYNC = /^(?:exists|(?:brotli|deflate|gunzip|gzip|inflate|unzip|zstd)\w*)Sync$/u;

/** How much of the caught error a value holds: all of it or one of its fields, its message, or an answer about it. */
type Share = "answer" | "text" | "whole";
const SHARES: readonly (Share | "none")[] = ["none", "answer", "text", "whole"];

interface Trail {
  readonly share: Share;
  readonly passed: boolean;
  readonly end: Node;
}

type Traced = ReadonlyMap<TsVariable, Share>;

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Keep the caught error or refused schema error as the `cause` of its replacement when callers may safely receive it.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      lostCause:
        "`{{name}}` replaces the caught error, so nobody can see what failed. Pass `{ cause: error }`, and let the class accept `options?: ErrorOptions` if it does not yet. If the class is not yours, log the error first.",
      lostIssues:
        "`{{name}}` drops `{{result}}.error`, which says why the schema refused the answer. Keep it with `{ cause: {{result}}.error }`, so that whoever logs or debugs the error can see it, and let the class accept `options?: ErrorOptions` if it does not yet. If the class is not yours, log the codes of the issues first.",
      lostIssuesBuiltIn:
        "`{{name}}` drops `{{result}}.error`, which says why the schema refused the answer. Keep it with `{ cause: {{result}}.error }`, so that whoever logs or debugs the error can see it.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const file = { filename: context.filename, cwd: context.cwd };
        return MAY_LOSE_A_CAUSE.test(context.sourceCode.text) &&
          !isTestFile(file) && !isStoryFile(file) && !isGeneratedFile(file, context.sourceCode.text);
      },
      CatchClause(node: ESTree.CatchClause): void {
        const source = context.sourceCode;
        const created = createdErrors(node.body, source);
        if (created.length === 0) return;
        const traced = traceCaughtError(node, source);
        for (const error of created) {
          if (
            !hasUnclearFailure(node, error, traced, source) || isKept(error, node, traced) ||
            isNamed(error, node, traced, source) || (classifiesFailure(error, node, source) && !quotesMessage(error, traced))
          ) continue;
          context.report({ node: error, messageId: "lostCause", data: { name: source.getText(error.callee) } });
        }
      },
      VariableDeclarator(node: ESTree.VariableDeclarator): void {
        const source = context.sourceCode;
        const refused = refusedAnswer(node, source);
        if (refused === null) return;
        walkFunction(refused.block, (child) => {
          if (child.type !== "ThrowStatement") return true;
          const error = unwrapExpression(child.argument);
          if (
            (error.type === "NewExpression" || error.type === "CallExpression") &&
            createsError(error, source) && !hasCauseOption(error) && refused.isLostAt(child)
          ) {
            const messageId = isBuiltInError(error.callee, source) ? "lostIssuesBuiltIn" : "lostIssues";
            context.report({ node: error, messageId, data: { name: source.getText(error.callee), result: refused.name } });
          }
          return false;
        });
      },
    };
  },
});

/** The outermost errors that this catch creates itself, without those of nested functions and nested catches. */
function createdErrors(body: Node, source: SourceCode): readonly (ESTree.CallExpression | ESTree.NewExpression)[] {
  const found: (ESTree.CallExpression | ESTree.NewExpression)[] = [];
  walkFunction(body, (node) => {
    if (node.type === "CatchClause") return false;
    if (node.type !== "NewExpression" && node.type !== "CallExpression" || !createsError(node, source)) return true;
    if (parentOf(node)?.type !== "ThrowStatement" || !isBuiltInError(node.callee, source)) found.push(node);
    return false;
  });
  return found;
}

function createsError(node: ESTree.CallExpression | ESTree.NewExpression, source: SourceCode): boolean {
  const name = calleeName(node.callee) ?? "";
  const thrown = parentOf(outerExpression(node))?.type === "ThrowStatement";
  if (NO_CAUSE_NAME.test(name)) return false;
  if (node.type === "CallExpression") return thrown && ERROR_NAME.test(name);
  return thrown || ERROR_NAME.test(name) || extendsError(node.callee, source);
}

function hasCauseOption(error: ESTree.CallExpression | ESTree.NewExpression): boolean {
  return error.arguments.some((argument) => {
    const value = unwrapExpression(argument);
    return value.type === "ObjectExpression" && value.properties.some((property) =>
      property.type === "SpreadElement" || getPropertyName(property) === "cause",
    );
  });
}

function extendsError(callee: Node, source: SourceCode): boolean {
  if (callee.type !== "Identifier") return false;
  const definition = findVariable(source.getScope(callee), callee.name)?.defs[0]?.node;
  return definition?.type === "ClassDeclaration" && definition.superClass !== null &&
    ERROR_NAME.test(calleeName(definition.superClass) ?? "");
}

function isBuiltInError(callee: Node, source: SourceCode): boolean {
  return callee.type === "Identifier" && BUILT_IN_ERRORS.has(callee.name) &&
    (findVariable(source.getScope(callee), callee.name)?.defs.length ?? 0) === 0;
}

/** The caught error and every variable made from it. */
function traceCaughtError(clause: ESTree.CatchClause, source: SourceCode): Traced {
  const traced = new Map<TsVariable, Share>();
  const pending: [TsVariable, Share][] = declaredShares(clause, "whole", source);
  for (let next = pending.pop(); next !== undefined; next = pending.pop()) {
    const [variable, share] = next;
    if (SHARES.indexOf(share) <= SHARES.indexOf(traced.get(variable) ?? "none")) continue;
    traced.set(variable, share);
    for (const read of readsOf(variable)) {
      const trail = follow(read, share, null);
      if (trail.end.type === "VariableDeclarator") pending.push(...declaredShares(trail.end, trail.share, source));
    }
  }
  return traced;
}

function declaredShares(
  declaration: ESTree.CatchClause | ESTree.VariableDeclarator,
  share: Share,
  source: SourceCode,
): [TsVariable, Share][] {
  const pattern = declaration.type === "CatchClause" ? declaration.param : declaration.id;
  const taken = pattern?.type === "ObjectPattern";
  return source.getDeclaredVariables(declaration).map((variable) =>
    [tsVariable(variable), taken && share === "whole" && TEXT_NAME.test(variable.name) ? "text" : share]);
}

function readsOf(variable: TsVariable): readonly Identifier[] {
  return variable.references.filter((reference) => reference.isRead()).map(({ identifier }) => identifier);
}

/** Follows a value outward to `stop`, or to the variable or the statement that receives it. */
function follow(start: Node, held: Share, stop: Node | null): Trail {
  let [node, share, passed]: [Node, Share, boolean] = [start, held, false];
  for (let parent = parentOf(node); parent !== null && node !== stop; parent = parentOf(node)) {
    if (parent.type === "VariableDeclarator") return { share, passed, end: parent };
    if (node.type.endsWith("Statement")) break;
    if (isAnswer(node, parent)) share = "answer";
    else if (share === "whole" && isText(node, parent)) share = "text";
    if (parent.type === "AssignmentExpression") passed = false;
    else if (parent.type === "CallExpression" && parent.callee !== node && share !== "answer") passed = true;
    node = parent;
  }
  return { share, passed, end: node };
}

function isAnswer(node: Node, parent: Node): boolean {
  switch (parent.type) {
    case "BinaryExpression":
      return COMPARISON.test(parent.operator);
    case "CallExpression":
      return parent.callee !== node && TEST_NAME.test(calleeName(parent.callee) ?? "");
    case "ConditionalExpression":
      return parent.test === node;
    case "LogicalExpression":
      return parent.operator === "&&" && parent.left === node;
    case "UnaryExpression":
      return true;
    default:
      return false;
  }
}

function isText(node: Node, parent: Node): boolean {
  switch (parent.type) {
    case "BinaryExpression":
      return parent.operator === "+";
    case "CallExpression":
      return parent.callee !== node && TEXT_NAME.test(calleeName(parent.callee) ?? "");
    case "MemberExpression":
      return parent.object === node && TEXT_NAME.test(getPropertyName(parent) ?? "");
    case "TemplateLiteral":
      return true;
    default:
      return false;
  }
}

/** Whether the try can fail for reasons that `error` does not name: outside work, or a different error that the try throws. */
function hasUnclearFailure(clause: ESTree.CatchClause, error: Node, traced: Traced, source: SourceCode): boolean {
  const rethrows = everyRead(traced).some(([read]) => parentOf(read)?.type === "ThrowStatement");
  let unclear = false;
  const quotes = quotesMessage(error, traced);
  const { block } = parentOf(clause) as ESTree.TryStatement;
  walkFunction(block, (node) => {
    if (node !== block && handlesItsErrors(node)) return false;
    unclear ||= isOutsideWork(node, quotes) || node.type === "ThrowStatement" && throwsOwnError(node, rethrows, source) &&
      source.getText(node.argument) !== source.getText(error);
    return !unclear;
  });
  return unclear;
}

function handlesItsErrors(block: Node): boolean {
  const parent = parentOf(block);
  return parent?.type === "TryStatement" && parent.block === block && parent.handler !== null;
}

/** Reading a body can fail only because it is malformed or broke off. A catch that quotes the message does not say which. */
function isOutsideWork(node: Node, quotes: boolean): boolean {
  switch (node.type) {
    case "AwaitExpression": {
      const awaited = unwrapExpression(node.argument);
      const name = awaited.type === "CallExpression" ? calleeName(awaited.callee) ?? "" : "";
      return !PURE_CHECK.test(name) && (quotes || !BODY_DECODERS.has(name));
    }
    case "CallExpression": {
      const name = calleeName(node.callee) ?? "";
      return name.endsWith("Sync") && !PURE_SYNC.test(name);
    }
    case "ForOfStatement":
      return node.await;
    default:
      return false;
  }
}

function throwsOwnError({ argument }: ESTree.ThrowStatement, rethrows: boolean, source: SourceCode): boolean {
  if (argument.type !== "NewExpression" && argument.type !== "CallExpression") return false;
  return !rethrows || isBuiltInError(argument.callee, source);
}

function quotesMessage(error: Node, traced: Traced): boolean {
  return everyRead(traced).some(([read, share]) => contains(error, read) && follow(read, share, error).share === "text");
}

/** Whether the new error, a call or a variable outside the catch receives the original. */
function isKept(error: Node, clause: ESTree.CatchClause, traced: Traced): boolean {
  return everyRead(traced).some(([read, held]) => {
    if (contains(error, read)) return follow(read, held, error).share === "whole";
    const { share, passed, end } = follow(read, held, null);
    const isHandedOver = end.type === "ExpressionStatement" ? share === "whole" || passed
      : end.type === "VariableDeclarator" && share === "whole" && passed;
    if (isHandedOver) return !isOnOtherPath(end, error, clause);
    return share === "whole" && !BRANCHES.has(end.type) && (contains(end, error) || isReachedAfter(end, error, clause));
  });
}

/** `controller.abort(new StoppedError()); throw error;` hands the original on. */
function isReachedAfter(exit: Node, error: Node, clause: ESTree.CatchClause): boolean {
  return exit.type === "ThrowStatement" && !isOnOtherPath(exit, error, clause) && !isOnOtherPath(error, exit, clause);
}

/** Whether running `statement` means that `error` is not created: another branch, or one that ends the catch. */
function isOnOtherPath(statement: Node, error: Node, clause: ESTree.CatchClause): boolean {
  let node = statement;
  for (let parent = parentOf(node); parent !== null && node !== clause; parent = parentOf(node)) {
    const isBranch = parent.type === "IfStatement" || node.type === "SwitchCase";
    if (isBranch && !contains(node, error)) {
      const ends = node.type === "SwitchCase" ? node.consequent.some(leavesFunction) : leavesFunction(node);
      if (ends || contains(parent, error)) return true;
    }
    node = parent;
  }
  return false;
}

function leavesFunction(node: Node): boolean {
  return node.type !== "BreakStatement" && unconditionallyTerminates(node);
}

/** A constructor can distinguish failures by code without disclosing the original error. */
function classifiesFailure(
  error: ESTree.NewExpression | ESTree.CallExpression,
  clause: ESTree.CatchClause,
  source: SourceCode,
): boolean {
  if (error.type !== "NewExpression" || error.callee.type !== "Identifier" || isBuiltInError(error.callee, source)) return false;
  const localValue = (node: Node): Node => {
    const value = unwrapExpression(node);
    if (value.type !== "Identifier") return value;
    const initializer = stableConstInitializer(source, value);
    return initializer !== null && contains(clause.body, initializer.declaration)
      ? unwrapExpression(initializer.value)
      : value;
  };
  return error.arguments.some((argument) => {
    const choice = localValue(argument);
    if (choice.type !== "ConditionalExpression") return false;
    const yes = failureCode(choice.consequent);
    const no = failureCode(choice.alternate);
    if (yes === null || no === null) return false;
    return checksCaughtField(localValue(choice.test), [yes, no], clause, source);
  });
}

function failureCode(node: Node): string | null {
  const code = staticString(node);
  return code !== null && /^[a-z][a-z0-9_]*$/iu.test(code) ? code : null;
}

/** Accept a literal comparison, optionally guarded by an abort check and an Error type guard. */
function checksCaughtField(
  test: Node,
  codes: readonly [string, string],
  clause: ESTree.CatchClause,
  source: SourceCode,
): boolean {
  const caught = (node: Node) => {
    if (node.type !== "Identifier") return false;
    const binding = findVariable(source.getScope(node), node.name);
    return binding !== null && binding.identifiers[0] === clause.param && stableValueBinding(binding);
  };
  let comparison = test;
  const abortCheck = test.type === "LogicalExpression" && test.operator === "||";
  if (abortCheck) {
    if (!checksAbortSignal(test.left, source)) return false;
    comparison = unwrapExpression(test.right);
  }
  if (comparison.type === "LogicalExpression" && comparison.operator === "&&") {
    const guard = comparison.left;
    if (guard.type !== "BinaryExpression" || guard.operator !== "instanceof" ||
      !caught(guard.left) || !isBuiltInErrorBase(guard.right) || !isBuiltInError(guard.right, source)) return false;
    comparison = unwrapExpression(comparison.right);
  }
  if (comparison.type !== "BinaryExpression" || comparison.operator !== "===" ||
    comparison.left.type !== "MemberExpression" || !caught(comparison.left.object)) return false;
  return matchesFailureCode(getPropertyName(comparison.left), failureCode(comparison.right), codes, abortCheck);
}

function checksAbortSignal(node: Node, source: SourceCode): boolean {
  if (node.type !== "MemberExpression" || getPropertyName(node) !== "aborted" || node.object.type !== "Identifier") return false;
  const signal = node.object;
  const binding = findVariable(source.getScope(signal), signal.name);
  if (binding === null || !stableValueBinding(binding)) return false;
  const definition = binding.defs[0];
  if (definition?.type === "Parameter" && definition.name.type === "Identifier") {
    const type = definition.name.typeAnnotation?.typeAnnotation;
    return type?.type === "TSTypeReference" && type.typeName.type === "Identifier" && type.typeName.name === "AbortSignal" &&
      (findVariable(source.getScope(type.typeName), "AbortSignal")?.defs.length ?? 0) === 0;
  }
  const call = stableConstInitializer(source, signal)?.value;
  if (call?.type !== "CallExpression" || call.callee.type !== "MemberExpression" || getPropertyName(call.callee) !== "timeout") return false;
  const owner = call.callee.object;
  return owner.type === "Identifier" && owner.name === "AbortSignal" && (findVariable(source.getScope(owner), owner.name)?.defs.length ?? 0) === 0;
}

/** Only the positive branch may name the tested failure, optionally prefixed by its phase. */
function matchesFailureCode(
  field: string | null,
  value: string | null,
  [yes, no]: readonly [string, string],
  abortCheck: boolean,
): boolean {
  if (value === null || (field !== "code" && field !== "name") ||
    (abortCheck && (field !== "name" || (value !== "TimeoutError" && value !== "AbortError")))) return false;
  const reason = (field === "name" ? value.replace(/Error$/u, "") : value).toLowerCase();
  const namesReason = (code: string) => code === reason || code.endsWith(`_${reason}`);
  return reason !== "" && namesReason(yes.toLowerCase()) && !namesReason(no.toLowerCase());
}

/** Whether the new error stands behind a condition that already says what failed. */
function isNamed(error: Node, clause: ESTree.CatchClause, traced: Traced, source: SourceCode): boolean {
  const names = (test: Node, holds: boolean) => namesFailure(test, holds, traced, source);
  let node = error;
  for (let parent = parentOf(node); parent !== null && node !== clause; parent = parentOf(node)) {
    switch (parent.type) {
      case "ConditionalExpression":
      case "IfStatement":
        if (parent.test !== node && names(parent.test, parent.consequent === node)) return true;
        break;
      case "BlockStatement":
        if (followsNamingExit(parent.body, node, names)) return true;
        break;
      case "SwitchCase":
        if (parent.test !== null && namesCase(parent, names) || followsNamingExit(parent.consequent, node, names)) return true;
        break;
      default:
        break;
    }
    node = parent;
  }
  return false;
}

/** `if (!isConflict(error)) throw error;` leaves only conflicts for the statements behind it. */
function followsNamingExit(
  statements: readonly Node[],
  node: Node,
  names: (test: Node, holds: boolean) => boolean,
): boolean {
  return statements.slice(0, statements.indexOf(node)).some((statement) =>
    statement.type === "IfStatement" && unconditionallyTerminates(statement.consequent) && names(statement.test, false));
}

function namesCase(branch: ESTree.SwitchCase, names: (test: Node, holds: boolean) => boolean): boolean {
  const { discriminant } = parentOf(branch) as ESTree.SwitchStatement;
  const isTrue = discriminant.type === "Literal" && discriminant.value === true;
  return isTrue ? branch.test !== null && names(branch.test, true) : names(discriminant, true);
}

/** Whether `test` being `holds` tells which failure it is. That something is an `Error` tells nothing. */
function namesFailure(test: Node, holds: boolean, traced: Traced, source: SourceCode): boolean {
  const node = unwrapExpression(test);
  const recurse = (inner: Node, value: boolean) => namesFailure(inner, value, traced, source);
  const speaksOfFailure = () => mentions(node, traced) || INTERRUPTION.test(source.getText(node));
  switch (node.type) {
    case "BinaryExpression": {
      if (node.operator === "in") return false;
      if (node.operator === "instanceof") return speaksOfFailure() && holds !== isBuiltInErrorBase(node.right);
      const sides = [node.left, node.right];
      if (sides.some(isTypeQuestion) || !mentions(node, traced) && sides.some(isSetting)) return false;
      return speaksOfFailure() && holds !== node.operator.startsWith("!");
    }
    case "CallExpression":
      return speaksOfFailure() && holds !== (calleeName(node.callee) === "isError");
    case "Identifier":
      return holds && speaksOfFailure() && !holdsWhole(node, traced);
    case "LogicalExpression":
      return recurse(node.left, holds) || recurse(node.right, holds);
    case "UnaryExpression":
      return node.operator === "!" && recurse(node.argument, !holds);
    default:
      return holds && speaksOfFailure();
  }
}

function isBuiltInErrorBase(node: Node): boolean {
  return node.type === "Identifier" && node.name === "Error";
}

function isTypeQuestion(node: Node): boolean {
  return node.type === "UnaryExpression" && node.operator === "typeof";
}

/** `timeoutMs > 0` and `timeout === undefined` ask about a setting, not about what happened. */
function isSetting(compared: Node): boolean {
  return compared.type === "Literal" && typeof compared.value === "number" ||
    compared.type === "Identifier" && compared.name === "undefined";
}

function mentions(node: Node, traced: Traced): boolean {
  return everyRead(traced).some(([read]) => contains(node, read));
}

function holdsWhole(node: Node, traced: Traced): boolean {
  return everyRead(traced).some(([read, share]) => read === node && share === "whole");
}

function everyRead(traced: Traced): readonly (readonly [Identifier, Share])[] {
  return [...traced].flatMap(([variable, share]) => readsOf(variable).map((read) => [read, share] as const));
}

/** Visits a function's own nodes from the outside in. `visit` answers whether to go deeper. */
function walkFunction(node: Node, visit: (node: Node) => boolean): void {
  if (isFunction(node) || !visit(node)) return;
  forEachOwnAstChild(node, (child) => { walkFunction(child, visit); });
}
