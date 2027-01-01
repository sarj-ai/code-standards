/**
 * @fileoverview require-camelcase-properties — require camelCase where a property gets its name, not where it is used.
 */

import { defineRule, type ESTree, type Node } from "../types.js";
import { parentOf } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile } from "../utils/paths.js";
import { isWireProperty } from "../utils/is-wire-property.js";

const NAME = "require-camelcase-properties";

const SNAKE_CASE_RE = /^[a-z][a-z0-9]*(?:_[a-z0-9]+)+$/u;
const JAVASCRIPT_FILE_RE = /\.[cm]?jsx?$/iu;
const UPSTREAM_BUNDLE_HEADER = "/*! Generated for Oxlint by Sarj. Modified: rule selection, compatibility adapters, bundling and minification.";

interface PropertyNode {
  readonly computed?: boolean;
  readonly key: Node;
}

export default defineRule({
  meta: {
    type: "suggestion",
    docs: {
      description: "Require camelCase property names in declarations outside recognizable external contracts.",
      url: docsUrl(NAME),
    },
    schema: [],
    defaultOptions: [],
    messages: {
      requireCamelcaseProperty:
        "Property `{{name}}` must use camelCase. If an external contract fixes this name, quote it.",
    },
  },
  createOnce(context) {
    function checkPropertyNode({ computed, key }: PropertyNode): void {
      if (computed === true || key.type !== "Identifier" || !SNAKE_CASE_RE.test(key.name) || isWireProperty(context.sourceCode, key)) return;
      context.report({ node: key, messageId: "requireCamelcaseProperty", data: { name: key.name } });
    }
    // Every visited node type below has `key` (and optionally `computed`).
    const checkProperty = (node: Node): void => checkPropertyNode(node as unknown as PropertyNode);

    return {
      before() {
        const text = context.sourceCode.text;
        if (text.startsWith(UPSTREAM_BUNDLE_HEADER) || isGeneratedFile({ filename: context.filename, cwd: context.cwd }, text)) return false;
        return undefined;
      },
      AccessorProperty: checkProperty,
      AssignmentExpression({ left }: ESTree.AssignmentExpression): void {
        // A JavaScript assignment may be the property's only declaration.
        if (left.type === "MemberExpression" && JAVASCRIPT_FILE_RE.test(context.filename)) {
          checkPropertyNode({ key: left.property, computed: left.computed });
        }
      },
      MethodDefinition: checkProperty,
      Property(node): void {
        // A renaming pattern only reads the property.
        if (node.shorthand || parentOf(node)?.type !== "ObjectPattern") checkPropertyNode(node);
      },
      PropertyDefinition: checkProperty,
      TSAbstractAccessorProperty: checkProperty,
      TSAbstractMethodDefinition: checkProperty,
      TSAbstractPropertyDefinition: checkProperty,
      TSMethodSignature: checkProperty,
      TSPropertySignature: checkProperty,
    };
  },
});
