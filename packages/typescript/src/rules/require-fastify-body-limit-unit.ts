/** @fileoverview require-fastify-body-limit-unit — Name the byte unit of static Fastify request body caps. */

import {
  defineRule,
  type ESTree,
  type Node,
  type SourceCode,
  type TsVariable,
} from "../types.js";
import {
  directArgumentCall,
  isErasedExpression,
  outerExpression,
  parentOf,
  unwrapExpression,
} from "../utils/ast.js";
import { splitIdentifier } from "../utils/comments.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import {
  stableConstInitializer,
  stableValueBinding,
  typeOnlyReference,
} from "../utils/stable-value-binding.js";
import { staticPropertyName, staticValue } from "../utils/static-string.js";
import {
  importsFastify,
  isFastifyFactoryCall,
  isFastifyReceiver,
} from "./_fastify.js";

const NAME = "require-fastify-body-limit-unit";
const ROUTE_METHODS: ReadonlySet<string> = new Set([
  "all",
  "delete",
  "get",
  "head",
  "options",
  "patch",
  "post",
  "put",
  "trace",
]);

function fastifyOptionsArgument(
  call: ESTree.CallExpression,
  source: SourceCode,
): Node | undefined {
  const callee = unwrapExpression(call.callee);
  const method =
    callee.type === "MemberExpression"
      ? staticPropertyName(callee, source)
      : null;
  let index: number;
  if (
    callee.type === "MemberExpression" &&
    method !== null &&
    (method === "route" ||
      method === "addContentTypeParser" ||
      ROUTE_METHODS.has(method))
  ) {
    if (!isFastifyReceiver(callee.object, source)) return undefined;
    index = method === "route" ? 0 : 1;
  } else if (isFastifyFactoryCall(call, source)) {
    index = 0;
  } else {
    return undefined;
  }
  if (
    call.arguments
      .slice(0, index + 1)
      .some((argument) => argument.type === "SpreadElement")
  )
    return undefined;
  return call.arguments[index];
}

function isFastifyOptionsRead(identifier: Node, source: SourceCode): boolean {
  const call = directArgumentCall(identifier);
  return (
    call !== null &&
    fastifyOptionsArgument(call, source) === outerExpression(identifier)
  );
}

function limitPropertyValue(
  options: ESTree.ObjectExpression,
  source: SourceCode,
): Node | null {
  for (const property of options.properties.toReversed()) {
    if (property.type !== "Property") return null;
    const name = staticPropertyName(property, source);
    if (name === null) return null;
    if (name === "bodyLimit")
      return property.kind === "init" && !property.method
        ? property.value
        : null;
  }
  return null;
}

function unnamedByteCount(input: Node, source: SourceCode): Node | null {
  let expression = input;
  let bindingSite: Node | undefined;
  for (;;) {
    if (isErasedExpression(expression)) {
      if (
        "typeAnnotation" in expression &&
        !isPlainNumberType(expression.typeAnnotation)
      )
        return null;
      expression = expression.expression;
      continue;
    }
    if (expression.type !== "Identifier")
      return isPositiveByteCount(expression) ? (bindingSite ?? input) : null;
    if (namesBytes(expression.name)) return null;
    const initializer = stableConstInitializer(source, expression);
    if (
      initializer === null ||
      initializer.declaration.id.type !== "Identifier"
    )
      return null;
    const declaration = initializer.declaration.id;
    if (!isPlainNumberType(declaration.typeAnnotation?.typeAnnotation))
      return null;
    bindingSite ??= declaration;
    expression = initializer.value;
  }
}

function isPlainNumberType(type: Node | undefined): boolean {
  return (
    type === undefined ||
    type.type === "TSNumberKeyword" ||
    (type.type === "TSTypeReference" &&
      type.typeName.type === "Identifier" &&
      type.typeName.name === "const")
  );
}

function isPositiveByteCount(expression: Node): boolean {
  const evaluated = staticValue(expression)?.value;
  return (
    typeof evaluated === "number" &&
    Number.isSafeInteger(evaluated) &&
    evaluated > 0
  );
}

function namesBytes(name: string): boolean {
  return splitIdentifier(name).some(
    (word) =>
      word === "byte" ||
      word === "bytes" ||
      word === "octet" ||
      word === "octets",
  );
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description:
        "Put bytes in the name of a static Fastify request body limit.",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      nameBytes:
        "Give the value of Fastify's bodyLimit a name that states the byte unit, such as MAX_UPLOAD_BYTES.",
    },
  },
  createOnce(context) {
    const reported = new Set<Node>();
    let safeOptionBindings = new WeakMap<TsVariable, boolean>();

    function optionObject(argument: Node, source: SourceCode): Node {
      const value = unwrapExpression(argument);
      if (value.type !== "Identifier") return value;
      const initializer = stableConstInitializer(source, value);
      if (initializer === null) return value;
      const { variable } = initializer;
      let safe = safeOptionBindings.get(variable);
      if (safe === undefined) {
        const statement = parentOf(initializer.declaration);
        safe =
          statement !== null &&
          parentOf(statement)?.type !== "ExportNamedDeclaration" &&
          stableValueBinding(
            variable,
            (reference) =>
              typeOnlyReference(reference) ||
              isFastifyOptionsRead(reference.identifier, source),
          );
        safeOptionBindings.set(variable, safe);
      }
      return safe ? unwrapExpression(initializer.value) : value;
    }

    return {
      before() {
        reported.clear();
        safeOptionBindings = new WeakMap();
        const source = context.sourceCode;
        const file = { filename: context.filename, cwd: context.cwd };
        return (
          /\.(?:[cm]?ts|tsx)$/iu.test(context.filename) &&
          importsFastify(source) &&
          !isTestFile(file) &&
          !isGeneratedFile(file, source.text)
        );
      },
      CallExpression(node) {
        const source = context.sourceCode;
        const argument = fastifyOptionsArgument(node, source);
        if (argument === undefined) return;
        const options = optionObject(argument, source);
        if (options.type !== "ObjectExpression") return;
        const limit = limitPropertyValue(options, source);
        if (limit === null) return;
        const target = unnamedByteCount(limit, source);
        if (target === null || reported.has(target)) return;
        reported.add(target);
        context.report({ node: target, messageId: "nameBytes" });
      },
    };
  },
});
