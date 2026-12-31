/**
 * @fileoverview no-forced-scroll-to-end — an effect that follows a growing list must let the reader scroll up.
 */

import { defineRule, type ESTree, type Node, type SourceCode, type TsVariable } from "../types.js";
import { contains, forEachOwnAstChild, isFunction, parentOf, unwrapChain } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { reactHook } from "../utils/react-prop-bindings.js";
import { hookTupleElement } from "../utils/react-transition.js";
import { enclosingFunction } from "../utils/stable-value-binding.js";
import { getPropertyName } from "../utils/static-string.js";
import { calledName, type FunctionNode, isProductCode, ServerReadTrace, some, words } from "./_server-reads.js";

const NAME = "no-forced-scroll-to-end";
const EFFECTS = ["useEffect", "useLayoutEffect"] as const;
/** Methods whose result changes when the list grows. `find` isn't one: it picks a selected item. */
const LIST_METHOD = /^(?:at|filter|map|slice)$/u;
const SCROLL_METHOD = /^scroll(?:To)?$/u;
const OPEN_NAME = /\bopen\b/u;
const HOOK_NAME = /^use[A-Z]/u;
const LIST_TYPE = /^(?:readonly .+|.+\[\]|(?:Readonly)?Array<.+>)$/u;
const COUNT_NAME = /\b(?:count|length|size|total)\b/u;
/** Sizes of the content. `scrollTop` isn't one: it says where the reader is. */
const CONTENT_SIZE = /^(?:(?:client|offset|scroll)Height|offsetTop)$/u;

/** A value that a list was read from. `isPart` says that it is an item or a computed value, not the value itself. */
interface Origin {
  readonly variable: TsVariable;
  readonly path: string;
  readonly isPart: boolean;
}

/** What the conditions of one effect are compared with. */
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
    const list = this.#dependencies.find((dependency) => this.#grows(dependency, lists));
    if (list === undefined) return null;
    this.#trace.follow([start]);
    let forced: { readonly list: Node; readonly pin: string | null } | null = null;
    return some(this.#component, (node) => {
      const ref = this.#scrolledToEnd(node, lists);
      if (ref === null) return false;
      const way = { lists, ref, start };
      for (const tests of this.#routes(node, start, new Set())) {
        const pin = tests.map((test) => this.#rearmedPin(test, way)).find((found) => found !== null) ?? null;
        if (pin !== null || tests.every((test) => this.#saysNothing(test, way))) forced ??= { list, pin };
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

  /** Whether the value changes with a list that is shown here, or that a hook gets to follow. */
  #grows(value: Node, lists: readonly Node[]): boolean {
    return this.#comesFrom(value, lists) || HOOK_NAME.test(nameOf(this.#component)) && this.#origins(value).some(({ variable }) => this.#isListParameter(variable));
  }

  /** Whether this parameter is typed as a list, is named or passed as a count, or its `length` or that of its property is read. */
  #isListParameter(variable: TsVariable): boolean {
    const [name] = variable.identifiers;
    if (variable.defs[0]?.type !== "Parameter" || name?.type !== "Identifier") return false;
    const type = name.typeAnnotation?.typeAnnotation;
    const index = this.#component.params.findIndex((parameter) => parameter === name);
    return type != null && LIST_TYPE.test(this.#source.getText(type)) || COUNT_NAME.test(words(variable.name)) ||
      some(this.#component, (node) => calledName(node) === "length" && this.#origins(node).some((origin) => origin.variable === variable)) ||
      some(this.#source.ast, (node) => node.type === "CallExpression" && calledName(node.callee) === nameOf(this.#component) && node.arguments[index] !== undefined && calledName(unwrapChain(node.arguments[index])) === "length");
  }

  #comesFrom(dependency: Node, lists: readonly Node[]): boolean {
    const origins = this.#origins(dependency);
    return lists.flatMap((list) => this.#origins(list)).some((shown) =>
      origins.some(({ variable, path }) => variable === shown.variable && `${shown.path}.`.startsWith(`${path}.`)));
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
    const origins = [{ variable, path: "", isPart: false }, ...init === null ? [] : this.#origins(init)];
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
      return LIST_METHOD.test(getPropertyName(callee) ?? "") && !isFirst ? this.#parts([callee.object]) : [];
    }
    return node.arguments.length === 1 ? this.#parts(node.arguments) : [];
  }

  /** The value that a variable is declared with. */
  #initOf(node: Node): Node | null {
    const declarator = this.#trace.variable(node)?.defs[0]?.node;
    return declarator?.type === "VariableDeclarator" && declarator.id.type === "Identifier" && declarator.init !== null ? unwrapChain(declarator.init) : null;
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
  #routes(node: Node, start: FunctionNode, seen: ReadonlySet<Node>): readonly (readonly Node[])[] {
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
      return isPresent || this.#measuresContent(node) || this.#asksIfGrown(node, way);
    }
    const init = this.#initOf(node);
    if (init?.type === "BinaryExpression") return this.#saysNothing(init, way);
    const name = calledName(node) ?? "";
    return name === "length" || OPEN_NAME.test(words(name)) || this.#refOf(node) === way.ref;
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
    const isKept = ref !== null && some(way.start, (node) => node.type === "AssignmentExpression" && this.#refOf(node.left) === ref);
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

  /** The ref in this condition that the effect itself sets to true when the list grows, so that it spares nobody. */
  #rearmedPin(test: Node, way: Way): string | null {
    let pin: string | null = null;
    some(test, (tested) => {
      const ref = this.#refOf(tested);
      return ref !== null && some(way.start, (node) => {
        const isSet = node.type === "AssignmentExpression" && node.right.type === "Literal" && node.right.value === true && this.#refOf(node.left) === ref;
        if (isSet && this.#routes(node, way.start, new Set()).some((tests) => tests.some((condition) => this.#asksIfGrown(condition, way)) && tests.every((condition) => this.#saysNothing(condition, way)))) pin = ref.name;
        return pin !== null;
      });
    });
    return pin;
  }

  #asksIfGrown(test: Node, way: Way): boolean {
    return some(test, (node) => node.type === "BinaryExpression" && (this.#hasGrown(node.left, node.right, way) || this.#hasGrown(node.right, node.left, way)));
  }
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

function topOf(options: ESTree.ObjectExpression): Node | null {
  const top = options.properties.find((property) => property.type === "Property" && getPropertyName(property) === "top");
  return top?.type === "Property" ? top.value : null;
}

/** The tests that decide whether this child of the parent runs. */
function conditionsBefore(child: Node, parent: Node): readonly Node[] {
  if (parent.type === "IfStatement" || parent.type === "ConditionalExpression") return child === parent.test ? [] : [parent.test];
  if (parent.type === "LogicalExpression") return child === parent.right ? [parent.left] : [];
  if (parent.type !== "BlockStatement") return [];
  return parent.body.slice(0, parent.body.findIndex((statement) => statement === child)).flatMap((statement) =>
    ownNodes(statement).some(({ type }) => type === "ReturnStatement")
      ? ownNodes(statement).flatMap((node) => node.type === "IfStatement" ? [node.test] : [])
      : []);
}

/** The node and everything in it, without what its inner functions hold. */
function ownNodes(node: Node): readonly Node[] {
  const nodes: Node[] = [node];
  forEachOwnAstChild(node, (child) => { if (!isFunction(child)) nodes.push(...ownNodes(child)); });
  return nodes;
}

/** Null, undefined, a number or an empty string. Another text names a case, such as a message of the user. */
function isEmptyValue(node: Node): boolean {
  return node.type === "Literal" ? node.value === null || node.value === "" || typeof node.value === "number" : node.type === "Identifier" && node.name === "undefined";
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
