/**
 * @fileoverview no-forced-scroll-to-end — an effect that follows a growing list must let the reader scroll up.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, isFunction, parentOf, unconditionallyTerminates, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isLoop, type Loop } from "../utils/loop-flow.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { hookTupleElement } from "../utils/react-transition.js";
import { enclosingFunction, stableConstInitializer } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { calledName, type FunctionNode, isProductCode, ServerReadTrace, some, words } from "./_server-reads.js";

const NAME = "no-forced-scroll-to-end";
const EFFECTS = ["useEffect", "useLayoutEffect"] as const;
/** Methods whose result changes when the list grows. `find` isn't one: it picks a selected item. */
const LIST_METHOD = /^(?:at|filter|map|slice)$/u;
const SCROLL_METHOD = /^scroll(?:To)?$/u;
const OPEN_NAME = /^(?:is ?)?open$/u;
const HOOK_NAME = /^use[A-Z]/u;
const LIST_TYPE = /^(?:readonly .+|.+\[\]|(?:Readonly)?Array<.+>)$/u;
const TEXT_TYPE = /^string(?!\[)/u;
const COUNT_NAME = /\b(?:count|length|size|total)\b/u;
/** Sizes of the content. `scrollTop` isn't one: it says where the reader is. */
const CONTENT_SIZE = /^(?:(?:client|offset|scroll)Height|offsetTop)$/u;

/** A value that a list was read from. `isPart` says that it is an item or a computed value, not the value itself, and `isChosen` that a filter left some rows out. */
interface Origin {
  readonly variable: TsVariable;
  readonly path: string;
  readonly isPart: boolean;
  readonly isChosen: boolean;
}

/** What the conditions of one effect are compared with. */
interface Condition {
  readonly test: Node;
  /** Switch selectors can restrict a route without requiring the test to be truthy or falsy. */
  readonly runsWhen: boolean | null;
}

interface Way {
  readonly lists: readonly Node[];
  readonly ref: TsVariable;
  readonly start: FunctionNode;
}

/** One effect that scrolls. */
class FollowingEffect {
  readonly #source: SourceCode;
  readonly #component: FunctionNode;
  readonly #trace: ServerReadTrace;
  readonly #start: FunctionNode | null;
  readonly #dependencies: readonly Node[];
  readonly #resolving = new Set<TsVariable>();

  constructor(source: SourceCode, effect: ESTree.CallExpression, component: FunctionNode) {
    const [callback, dependencies] = effect.arguments;
    this.#source = source;
    this.#component = component;
    this.#trace = new ServerReadTrace(source, component, null, () => false);
    this.#start = this.#trace.functionOf(callback);
    this.#dependencies = dependencies?.type === "ArrayExpression" ? dependencies.elements.filter((element) => element !== null) : [];
  }

  /** The first scroll to the end that runs for a new row without asking where the reader is. */
  forced(): { readonly list: Node; readonly pin: string | null } | null {
    const start = this.#start;
    if (start === null) return null;
    const lists = this.#shownLists();
    const list = this.#dependencies.find((dependency) => !this.#onlyOneRow(dependency) && this.#grows(dependency, lists));
    if (list === undefined) return null;
    this.#trace.follow([start]);
    let forced: { readonly list: Node; readonly pin: string | null } | null = null;
    return some(this.#component, (node) => {
      const ref = this.#scrolledToEnd(node, lists);
      if (ref === null) return false;
      const way = { lists, ref, start };
      for (const tests of this.#routes(node, start, new Set())) {
        const conditions = tests.flatMap((condition) => this.#requirements(condition));
        const pin = this.#rearmedPin(conditions, way);
        if (pin !== null || conditions.every((condition) => this.#permitsLaterRows(condition) && this.#saysNothing(condition.test, way))) forced ??= { list, pin };
      }
      return forced !== null;
    }) ? forced : null;
  }

  /** What this component renders as rows: the `.map` calls, and the array states that it gives to another component. */
  #shownLists(): readonly Node[] {
    const lists: Node[] = [];
    some(this.#component, (node) => {
      const isRows = node.type === "CallExpression" && calledName(unwrapChain(node.callee)) === "map";
      const isGiven = node.type === "JSXExpressionContainer" && parentOf(node)?.type === "JSXAttribute" && this.#isArrayState(node.expression);
      if (isRows) lists.push(node);
      if (isGiven) lists.push(node.expression);
      return false;
    });
    return lists;
  }

  #isArrayState(node: Node): boolean {
    const variable = this.#trace.variable(node);
    const declarator = variable?.defs[0]?.node;
    return variable !== null && declarator?.type === "VariableDeclarator" && hookTupleElement(this.#source, variable, "useState", 0) &&
      declarator.init?.type === "CallExpression" && declarator.init.arguments[0]?.type === "ArrayExpression";
  }

  /** Whether the value changes with a list that is shown here, or that a hook gets to follow. A filtered list that isn't shown can hold only the reader's own messages. */
  #grows(value: Node, lists: readonly Node[]): boolean {
    const origins = this.#origins(value).filter(({ isChosen }) => !isChosen);
    const isShown = lists.flatMap((list) => this.#origins(list)).some((shown) =>
      origins.some(({ variable, path }) => variable === shown.variable && `${shown.path}.`.startsWith(`${path}.`)));
    return isShown || HOOK_NAME.test(nameOf(this.#component)) && origins.some(({ variable }) => this.#isListParameter(variable));
  }

  /** The length of a tail slice can change from zero to one, but further appends cannot increase it. */
  #onlyOneRow(dependency: Node): boolean {
    const length = this.#constInitOf(dependency) ?? unwrapChain(dependency);
    if (length.type !== "MemberExpression" || getPropertyName(length) !== "length") return false;
    const array = unwrapChain(length.object);
    const variable = array.type === "Identifier" ? this.#trace.variable(array) : null;
    if (variable !== null && !variable.references.every(({ identifier, init }) => {
      const member = parentOf(identifier);
      const use = member === null ? null : parentOf(member);
      return init === true || member?.type === "MemberExpression" && member.object === identifier &&
        /^(?:at|length|map)$/u.test(getPropertyName(member) ?? "") &&
        !(use?.type === "AssignmentExpression" && use.left === member) && use?.type !== "UpdateExpression";
    })) return false;
    const slice = this.#constInitOf(array) ?? array;
    return slice.type === "CallExpression" && slice.callee.type === "MemberExpression" &&
      getPropertyName(slice.callee) === "slice" && slice.arguments.length === 1 && isLastIndex(slice.arguments[0]);
  }

  /** Whether this parameter isn't a text, and is typed as a list, is named or passed as a count, or its `length` or that of its property is read. */
  #isListParameter(variable: TsVariable): boolean {
    const [name] = variable.identifiers;
    if (variable.defs[0]?.type !== "Parameter" || name?.type !== "Identifier") return false;
    const annotation = name.typeAnnotation?.typeAnnotation;
    const type = annotation == null ? "" : this.#source.getText(annotation);
    if (TEXT_TYPE.test(type)) return false;
    const index = this.#component.params.findIndex((parameter) => parameter === name);
    return LIST_TYPE.test(type) || COUNT_NAME.test(words(variable.name)) ||
      some(this.#component, (node) => calledName(node) === "length" && this.#origins(node).some((origin) => origin.variable === variable)) ||
      some(this.#source.ast, (node) => node.type === "CallExpression" && calledName(node.callee) === nameOf(this.#component) && node.arguments[index] !== undefined && calledName(unwrapChain(node.arguments[index])) === "length");
  }

  /** The values whose growth changes this value. */
  #origins(input: Node): readonly Origin[] {
    const node = unwrapChain(input);
    if (node.type === "Identifier") return this.#originsOfVariable(node);
    if (node.type === "MemberExpression") return this.#originsOfMember(node);
    if (node.type === "CallExpression") return this.#originsOfCall(node);
    if (node.type === "ConditionalExpression") return this.#parts([node.consequent, node.alternate]);
    if (node.type === "LogicalExpression") return this.#parts([node.left, node.right]);
    return node.type === "TemplateLiteral" ? this.#parts(node.expressions) : [];
  }

  #parts(nodes: readonly Node[]): readonly Origin[] {
    return nodes.flatMap((node) => this.#origins(node)).map((origin) => ({ ...origin, isPart: true }));
  }

  #originsOfVariable(node: Node): readonly Origin[] {
    const variable = this.#trace.variable(node);
    if (variable === null || this.#resolving.has(variable)) return [];
    this.#resolving.add(variable);
    const init = this.#initOf(node);
    const origins = [{ variable, path: "", isPart: false, isChosen: false }, ...init === null ? [] : this.#origins(init)];
    this.#resolving.delete(variable);
    return origins;
  }

  #originsOfMember(node: ESTree.MemberExpression): readonly Origin[] {
    const name = getPropertyName(node);
    if (name === "length") return this.#parts([node.object]);
    if (name === null) return /\.length\b/u.test(this.#source.getText(node.property)) ? this.#parts([node.object]) : [];
    return this.#origins(node.object).map((origin) => origin.isPart ? origin : { ...origin, path: `${origin.path}.${name}` });
  }

  #originsOfCall(node: ESTree.CallExpression): readonly Origin[] {
    const callee = unwrapChain(node.callee);
    if (callee.type === "MemberExpression") {
      const isFirst = getPropertyName(callee) === "at" && node.arguments[0]?.type === "Literal";
      if (!LIST_METHOD.test(getPropertyName(callee) ?? "") || isFirst) return [];
      return this.#parts([callee.object]).map((origin) => getPropertyName(callee) === "filter" ? { ...origin, isChosen: true } : origin);
    }
    return node.arguments.length === 1 ? this.#parts(node.arguments) : [];
  }

  /** The value that a variable is declared with. */
  #initOf(node: Node): Node | null {
    const declarator = this.#trace.variable(node)?.defs[0]?.node;
    return declarator?.type === "VariableDeclarator" && declarator.id.type === "Identifier" && declarator.init !== null ? unwrapChain(declarator.init) : null;
  }

  #constInitOf(node: Node): Node | null {
    const expression = unwrapChain(node);
    const init = expression.type === "Identifier" ? stableConstInitializer(this.#source, expression) : null;
    return init === null ? null : unwrapChain(init.value);
  }

  /** The ref whose element this node scrolls to its end, or whose empty element it scrolls into view after a list. */
  #scrolledToEnd(node: Node, lists: readonly Node[]): TsVariable | null {
    if (node.type === "AssignmentExpression") {
      return node.left.type === "MemberExpression" && getPropertyName(node.left) === "scrollTop" && this.#isEnd(node.right) ? this.#refOf(node.left.object) : null;
    }
    const callee = node.type === "CallExpression" ? unwrapChain(node.callee) : null;
    if (node.type !== "CallExpression" || callee?.type !== "MemberExpression") return null;
    const ref = this.#refOf(callee.object);
    const method = getPropertyName(callee) ?? "";
    if (method === "scrollIntoView") return ref !== null && marksEnd(ref, lists) ? ref : null;
    return SCROLL_METHOD.test(method) && node.arguments.some((argument, index) => this.#isEnd(argument.type === "ObjectExpression" ? topOf(argument) : index === 1 ? argument : null)) ? ref : null;
  }

  /** The ref whose element this is. */
  #refOf(input: Node): TsVariable | null {
    const node = unwrapChain(input);
    if (node.type === "MemberExpression") return getPropertyName(node) === "current" ? this.#trace.variable(node.object) : null;
    const init = this.#initOf(node);
    return init?.type === "MemberExpression" ? this.#refOf(init) : null;
  }

  #isEnd(input: Node | null): boolean {
    if (input === null) return false;
    const node = unwrapChain(input);
    if (node.type === "BinaryExpression") return this.#isEnd(node.left) && calledName(unwrapChain(node.right)) === "clientHeight";
    if (node.type === "ConditionalExpression") return (this.#isEnd(node.consequent) || this.#isEnd(node.alternate)) && this.#measuresContent(node.test);
    if (node.type === "MemberExpression") return getPropertyName(node) === "scrollHeight";
    const init = this.#initOf(node);
    return init !== null && this.#isEnd(init);
  }

  /** The conditions on each way from the effect to this node. */
  #routes(node: Node, start: FunctionNode, seen: ReadonlySet<Node>): readonly (readonly Condition[])[] {
    if (node === start) return [[]];
    const parent = parentOf(node);
    if (parent === null || seen.has(node)) return [];
    if (isFunction(node)) return this.#trace.sites(node).flatMap((site) => this.#routes(site, start, new Set([...seen, node])));
    const tests = conditionsBefore(node, parent);
    return this.#routes(parent, start, seen).map((route) => [...route, ...tests]);
  }

  /** Whether a condition only asks if the element exists, the list has rows or grew, the view is open, or how large the content is. */
  #saysNothing(input: Node, way: Way): boolean {
    const node = unwrapChain(input);
    if (node.type === "LogicalExpression") return this.#saysNothing(node.left, way) && this.#saysNothing(node.right, way);
    if (node.type === "UnaryExpression") return this.#saysNothing(node.argument, way);
    if (node.type === "BinaryExpression") {
      const isPresent = isEmptyValue(node.right) && (this.#saysNothing(node.left, way) || this.#grows(node.left, way.lists));
      const checksRowCount = node.right.type === "Literal" && typeof node.right.value === "number" &&
        this.#isCount(node.left) && this.#countsRows(node.left, way.lists);
      return isPresent || checksRowCount || this.#measuresContent(node) ||
        this.#hasGrown(node.left, node.right, way) || this.#hasGrown(node.right, node.left, way);
    }
    const init = this.#initOf(node);
    if (init?.type === "BinaryExpression") return this.#saysNothing(init, way);
    const name = calledName(node) ?? "";
    return name === "length" && this.#countsRows(node, way.lists) ||
      OPEN_NAME.test(words(name)) || this.#refOf(node) === way.ref;
  }

  #isCount(input: Node): boolean {
    const node = unwrapChain(input);
    const init = this.#initOf(node);
    return COUNT_NAME.test(words(calledName(node) ?? "")) || init !== null && this.#isCount(init);
  }

  #measuresContent(input: Node): boolean {
    const node = unwrapChain(input);
    if (node.type === "BinaryExpression" || node.type === "LogicalExpression") return this.#measuresContent(node.left) && this.#measuresContent(node.right);
    const init = this.#initOf(node);
    return node.type === "Literal" || CONTENT_SIZE.test(calledName(node) ?? "") || init !== null && this.#measuresContent(init);
  }

  /** Whether this compares the shown rows with what a ref kept of them from the run before. A list made for the count alone can hold only the reader's own messages. */
  #hasGrown(value: Node, kept: Node, way: Way): boolean {
    const ref = this.#refOf(kept);
    const isKept = ref !== null && some(way.start, (node) => node.type === "AssignmentExpression" &&
      node.operator === "=" && this.#refOf(node.left) === ref && this.#sameValue(node.right, value));
    return isKept && this.#countsRows(value, way.lists);
  }

  #countsRows(input: Node, lists: readonly Node[]): boolean {
    const node = unwrapChain(input);
    const variable = this.#trace.variable(node);
    if (variable !== null && lists.some((list) => this.#isUsedFor(variable, list))) return true;
    const from = node.type === "MemberExpression" && calledName(node) === "length" ? node.object : this.#initOf(node);
    return from === null ? node.type !== "CallExpression" && this.#grows(node, lists) : this.#countsRows(from, lists);
  }

  /** Whether the rows are read from this variable, directly or where their list is made. */
  #isUsedFor(variable: TsVariable, list: Node): boolean {
    const rows = list.type === "CallExpression" && list.callee.type === "MemberExpression" ? unwrapChain(list.callee.object) : list;
    const made = this.#initOf(rows);
    return variable.references.some(({ identifier }) => identifier === rows || made !== null && contains(made, identifier));
  }

  /** Split a condition only where both operands are required on this route. */
  #requirements({ test, runsWhen }: Condition): readonly Condition[] {
    const node = unwrapChain(test);
    if (runsWhen === null) return [{ test: node, runsWhen }];
    const init = this.#constInitOf(node);
    const expression = init ?? node;
    if (expression.type === "UnaryExpression" && expression.operator === "!") {
      return this.#requirements({ test: expression.argument, runsWhen: !runsWhen });
    }
    if (expression.type === "LogicalExpression" && expression.operator === (runsWhen ? "&&" : "||")) {
      return [expression.left, expression.right].flatMap((operand) => this.#requirements({ test: operand, runsWhen }));
    }
    return [{ test: node, runsWhen }];
  }

  /** Find a required pin that a growth branch sets before the effect reads it. */
  #rearmedPin(conditions: readonly Condition[], way: Way): string | null {
    for (const condition of conditions) {
      if (condition.runsWhen !== true) continue;
      const ref = this.#refOf(condition.test);
      if (ref === null || ref === way.ref) continue;
      const read = condition.test.type === "Identifier" ? this.#constInitOf(condition.test) : condition.test;
      if (read === null) continue;
      const resultKeys = conditions.flatMap(({ test, runsWhen }) => {
        const key = runsWhen === false ? this.#recordedResultKey(test, way) : null;
        return key === null ? [] : [key];
      });
      const unprotected = conditions.every((other) => other === condition ||
        this.#permitsLaterRows(other) && this.#saysNothing(other.test, way) ||
        other.runsWhen === false && this.#recordedResultKey(other.test, way) !== null ||
        other.runsWhen === true && this.#checksTarget(other.test, resultKeys, way));
      if (unprotected && some(way.start, (node) => this.#forcesPin(node, ref, read, conditions, way))) return ref.name;
    }
    return null;
  }

  #forcesPin(node: Node, ref: TsVariable, read: Node, conditions: readonly Condition[], way: Way): boolean {
    if (node.type !== "AssignmentExpression" || (node.operator !== "=" && node.operator !== "||=") ||
      node.right.type !== "Literal" || node.right.value !== true || this.#refOf(node.left) !== ref ||
      !canReachPinRead(node, read)) return false;
    return this.#routes(node, way.start, new Set()).some((route) => {
      const required = route.flatMap((condition) => this.#requirements(condition));
      return required.some((condition) => this.#asksIfGrown(condition, way)) &&
        required.every((condition) => this.#permitsLaterRows(condition) && this.#saysNothing(condition.test, way)) &&
        !this.#conflicts(required, conditions) && !this.#pinOverwritten(ref, node, read, required, way);
    });
  }

  #pinOverwritten(ref: TsVariable, write: Node, read: Node, required: readonly Condition[], way: Way): boolean {
    return some(way.start, (later) => {
      if (write.range[1] > later.range[0] || later.range[1] > read.range[0] || !this.#canClearPin(later, ref) ||
        !canReachPinRead(later, read)) return false;
      return this.#routes(later, way.start, new Set()).some((route) =>
        !this.#conflicts(required, route.flatMap((condition) => this.#requirements(condition))));
    });
  }

  #canClearPin(node: Node, ref: TsVariable): boolean {
    if (node.type === "UpdateExpression") return this.#refOf(node.argument) === ref;
    if (node.type !== "AssignmentExpression" || node.operator === "||=" || node.operator === "??=") return false;
    const staysTrue = (node.operator === "=" || node.operator === "&&=") && node.right.type === "Literal" && node.right.value === true;
    return !staysTrue && this.#refOf(node.left) === ref;
  }

  #conflicts(left: readonly Condition[], right: readonly Condition[]): boolean {
    return left.some(({ test, runsWhen }) => runsWhen !== null && right.some((other) =>
      other.runsWhen === !runsWhen && (test === other.test || this.#sameValue(test, other.test))));
  }

  #asksIfGrown({ test, runsWhen }: Condition, way: Way): boolean {
    const comparison = this.#constInitOf(test) ?? test;
    if (runsWhen !== true || comparison.type !== "BinaryExpression") return false;
    if (comparison.operator === ">") return this.#hasGrown(comparison.left, comparison.right, way);
    return comparison.operator === "<" && this.#hasGrown(comparison.right, comparison.left, way);
  }

  /** An exact or upper-bounded count can limit the reset or the scroll to the first rows. */
  #permitsLaterRows({ test, runsWhen }: Condition): boolean {
    const comparison = this.#constInitOf(test) ?? test;
    if (comparison.type !== "BinaryExpression") return true;
    const { left, operator, right } = comparison;
    const countFirst = right.type === "Literal" && typeof right.value === "number" && this.#isCount(left);
    const countLast = left.type === "Literal" && typeof left.value === "number" && this.#isCount(right);
    if (!countFirst && !countLast) return true;
    const greater = operator === ">" || operator === ">=";
    const less = operator === "<" || operator === "<=";
    if (runsWhen === true) return operator !== "===" && operator !== "==" && !(countFirst ? less : greater);
    return runsWhen === false && operator !== "!==" && operator !== "!=" && !(countFirst ? greater : less);
  }

  /** A nullable result key is compared with a ref the effect updates after choosing a scroll target. */
  #recordedResultKey(test: Node, way: Way): Node | null {
    if (test.type !== "LogicalExpression" || test.operator !== "&&") return null;
    const { left: present, right: equal } = test;
    if (present.type !== "BinaryExpression" || present.operator !== "!==" || present.right.type !== "Literal" || present.right.value !== null ||
      equal.type !== "BinaryExpression" || equal.operator !== "===") return null;
    const ref = this.#sameValue(present.left, equal.left) ? this.#refOf(equal.right)
      : this.#sameValue(present.left, equal.right) ? this.#refOf(equal.left) : null;
    const recordsResult = ref !== null && some(way.start, (node) => node.type === "AssignmentExpression" &&
      node.range[0] >= test.range[1] && node.operator === "=" &&
      this.#refOf(node.left) === ref && this.#sameValue(node.right, present.left));
    return recordsResult ? present.left : null;
  }

  /** A result key can select a different DOM target without checking the scroll position. */
  #checksTarget(test: Node, keys: readonly Node[], way: Way): boolean {
    if (test.type !== "BinaryExpression" || test.operator !== "==" || test.right.type !== "Literal" || test.right.value !== null) return false;
    const value = this.#initOf(test.left);
    if (value?.type !== "ConditionalExpression" || value.test.type !== "BinaryExpression" ||
      value.test.operator !== "===" || value.test.right.type !== "Literal" || value.test.right.value !== null) return false;
    const key = value.test.left;
    if (!keys.some((other) => this.#sameValue(key, other))) return false;
    const closest = unwrapChain(value.alternate);
    if (closest.type !== "CallExpression" || closest.callee.type !== "MemberExpression" || getPropertyName(closest.callee) !== "closest") return false;
    const last = unwrapChain(closest.callee.object);
    if (last.type !== "CallExpression" || last.callee.type !== "MemberExpression" || getPropertyName(last.callee) !== "at" ||
      !isLastIndex(last.arguments[0]) || last.callee.object.type !== "ArrayExpression" || last.callee.object.elements.length !== 1) return false;
    const [spread] = last.callee.object.elements;
    const query = spread?.type === "SpreadElement" ? unwrapChain(spread.argument) : null;
    return query?.type === "CallExpression" && query.callee.type === "MemberExpression" &&
      getPropertyName(query.callee) === "querySelectorAll" && this.#refOf(query.callee.object) === way.ref;
  }

  #sameValue(left: Node, right: Node): boolean {
    if (left.type === "Identifier" && right.type === "Identifier") {
      const binding = this.#trace.variable(left);
      if (binding !== null && binding === this.#trace.variable(right)) return true;
    }
    const leftInit = this.#constInitOf(left);
    if (leftInit?.type === "Identifier" || leftInit?.type === "MemberExpression") return this.#sameValue(leftInit, right);
    const rightInit = this.#constInitOf(right);
    if (rightInit?.type === "Identifier" || rightInit?.type === "MemberExpression") return this.#sameValue(left, rightInit);
    if (left.type !== "MemberExpression" || right.type !== "MemberExpression") return false;
    const property = getPropertyName(left);
    return property !== null && property === getPropertyName(right) && this.#sameValue(left.object, right.object);
  }
}

/** Whether a write can flow to a later read in the same callback. A reset before an exit or in the opposite branch does not defeat the guard. */
function canReachPinRead(write: Node, read: Node): boolean {
  if (enclosingFunction(write) !== enclosingFunction(read)) return false;
  let child: Node = write;
  for (let parent = parentOf(child); parent !== null && !isFunction(parent); parent = parentOf(child)) {
    if (parent.type === "BlockStatement") {
      const index = parent.body.findIndex((statement) => statement === child);
      for (const statement of parent.body.slice(index + 1)) {
        if (contains(statement, read)) return true;
        if (unconditionallyTerminates(statement)) return false;
      }
    }
    if (contains(parent, read)) return false;
    child = parent;
  }
  return false;
}

function nameOf(fn: FunctionNode): string {
  const owner = fn.id === null || fn.id === undefined ? parentOf(fn) : fn;
  return owner?.type === "VariableDeclarator" || owner === fn ? owner.id?.type === "Identifier" ? owner.id.name : "" : "";
}

/** Whether the ref is on an empty element after a list. */
function marksEnd(ref: TsVariable, lists: readonly Node[]): boolean {
  return ref.references.some(({ identifier }) => {
    const attribute = parentOf(parentOf(identifier) ?? identifier);
    const element = attribute?.type === "JSXAttribute" && attribute.name.name === "ref" ? parentOf(parentOf(attribute) ?? attribute) : null;
    return element?.type === "JSXElement" && element.children.every(({ type }) => type === "JSXText") && lists.some((list) => list.range[1] <= element.range[0]);
  });
}

function isLastIndex(node: Node | undefined): boolean {
  return node?.type === "UnaryExpression" && node.operator === "-" && node.argument.type === "Literal" && node.argument.value === 1;
}

function topOf(options: ESTree.ObjectExpression): Node | null {
  const top = options.properties.find((property) => property.type === "Property" && getPropertyName(property) === "top");
  return top?.type === "Property" ? top.value : null;
}

/** The tests that decide whether this child of its parent runs. */
function conditionsBefore(child: Node, parent: Node): readonly Condition[] {
  switch (parent.type) {
    case "IfStatement":
    case "ConditionalExpression":
      return child === parent.test ? [] : [{ test: parent.test, runsWhen: child === parent.consequent }];
    case "LogicalExpression":
      return child === parent.right ? [{ test: parent.left, runsWhen: parent.operator === "??" ? null : parent.operator === "&&" }] : [];
    case "SwitchCase": {
      const owner = parentOf(parent);
      if (child === parent.test || owner?.type !== "SwitchStatement" || owner.cases.every(({ test }) => test === null)) return [];
      return [owner.discriminant, ...(parent.test === null ? [] : [parent.test])].map((test) => ({ test, runsWhen: null }));
    }
    case "BlockStatement":
      return parent.body.slice(0, parent.body.findIndex((statement) => statement === child)).flatMap(conditionsAfter);
    default:
      return [];
  }
}

/** The conditions left after an earlier statement can return or throw. */
function conditionsAfter(statement: Node): readonly Condition[] {
  if (statement.type === "IfStatement") return conditionsAfterBranch(statement);
  if (statement.type === "BlockStatement") return statement.body.flatMap(conditionsAfter);
  if (statement.type === "TryStatement" && (statement.handler === null || unconditionallyTerminates(statement.handler.body))) {
    return statement.block.body.flatMap(conditionsAfter);
  }
  if (statement.type === "SwitchStatement") {
    const exits = statement.cases.filter(hasLocalExit);
    return exits.length === 0 ? [] : [statement.discriminant, ...exits.flatMap(({ test }) => test === null ? [] : [test])].map((test) => ({ test, runsWhen: null }));
  }
  return isLoop(statement) ? conditionsAfterLoop(statement) : [];
}

function conditionsAfterBranch(statement: ESTree.IfStatement): readonly Condition[] {
  if (unconditionallyTerminates(statement.consequent)) {
    return [{ test: statement.test, runsWhen: false }, ...statement.alternate === null ? [] : conditionsAfter(statement.alternate)];
  }
  if (statement.alternate === null) return [];
  const consequent = conditionsAfter(statement.consequent);
  if (unconditionallyTerminates(statement.alternate)) return [{ test: statement.test, runsWhen: true }, ...consequent];
  const alternate = conditionsAfter(statement.alternate);
  // Both arms have guards, but the branch taken determines which tests were evaluated.
  if (consequent.length > 0 && alternate.length > 0) {
    return [...consequent, ...alternate].map(({ test }) => ({ test, runsWhen: null }));
  }
  return [];
}

/** A loop guard can exit the callback without fixing which tests ran on any one iteration. */
function conditionsAfterLoop(loop: Loop): readonly Condition[] {
  const owner = enclosingFunction(loop);
  const guards: Condition[] = [];
  some(loop.body, (node) => {
    if (node.type === "IfStatement" && enclosingFunction(node) === owner && hasLocalExit(node)) {
      guards.push({ test: node.test, runsWhen: null });
    }
    return false;
  });
  return guards;
}

function hasLocalExit(node: Node): boolean {
  const owner = enclosingFunction(node);
  return some(node, (child) => (child.type === "ReturnStatement" || child.type === "ThrowStatement") && enclosingFunction(child) === owner);
}

/** Null, undefined or an empty string. Another text, or a number that isn't compared with a count, names a case, such as a message of the user. */
function isEmptyValue(node: Node): boolean {
  return node.type === "Literal" ? node.value === null || node.value === "" : node.type === "Identifier" && node.name === "undefined";
}

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Let the reader scroll up while an effect follows a growing list.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      askReader:
        "This effect scrolls to the end each time `{{list}}` changes, so a reader who scrolled up is pulled back down and can't read what came before. Return early while a `pinned` ref is false: `onScroll` sets it to true near the end and to false when `scrollTop` goes down, and sending a message sets it to true.",
      keepPin:
        "This effect sets `{{pin}}.current` to true each time a row is added, so checking it never spares a reader who scrolled up: they are pulled back down when `{{list}}` changes. Set it to true only near the end in `onScroll` and when the reader sends a message.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const { text } = context.sourceCode;
        return /\buse(?:Layout)?Effect\b/u.test(text) && /\bscroll(?:Height|IntoView)\b/u.test(text) && isProductCode(context);
      },
      CallExpression(node): void {
        const { sourceCode } = context;
        const component = EFFECTS.some((hook) => reactHook(sourceCode, node.callee, hook)) ? enclosingFunction(node) : null;
        const forced = component === null ? null : new FollowingEffect(sourceCode, node, component).forced();
        if (forced === null) return;
        const list = sourceCode.getText(forced.list);
        context.report(forced.pin === null ? { node: node.callee, messageId: "askReader", data: { list } } : { node: node.callee, messageId: "keepPin", data: { list, pin: forced.pin } });
      },
    };
  },
});
