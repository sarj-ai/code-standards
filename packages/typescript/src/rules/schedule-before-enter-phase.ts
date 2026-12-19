/** @fileoverview schedule-before-enter-phase — Require scheduling the exit step before entering a waiting run phase. */

import type { ESTree, Node } from "../types.js";
import { defineRule } from "../types.js";
import { forEachOwnAstChild, unwrapExpression } from "../utils/ast.js";
import { docsUrl } from "../utils/docs-url.js";
import { isGeneratedFile, isTestFile } from "../utils/paths.js";
import { getPropertyName } from "../utils/static-string.js";

const NAME = "schedule-before-enter-phase";

export default defineRule({
  meta: {
    type: "problem",
    docs: {
      description: "Schedule a run step's exit before calling run.enter(...).",
      url: docsUrl(NAME),
    },
    schema: [],
    messages: {
      enterBeforeSchedule:
        "Schedule the exit step (`run.schedule` / `scheduleOnce`) before calling `run.enter(...)` so a reset between the two writes cannot leave the run wedged.",
    },
  },
  createOnce(context) {
    return {
      before() {
        const text = context.sourceCode.text;
        if (!text.includes("enter") || !text.includes("schedule")) return false;
        const file = { filename: context.filename, cwd: context.cwd };
        return !isTestFile(file) && !isGeneratedFile(file, text);
      },
      Program(program) {
        for (const statement of program.body) {
          checkTopLevelStatement(statement, context);
        }
      },
    };
  },
});

function checkTopLevelStatement(
  statement: Node,
  context: { report: (descriptor: { node: Node; messageId: "enterBeforeSchedule" }) => void },
): void {
  const enters: ESTree.CallExpression[] = [];
  let firstScheduleStart: number | null = null;

  const visit = (node: Node): void => {
    if (node.type === "CallExpression") {
      if (isRunEnterCall(node)) {
        enters.push(node);
      } else if (isScheduleCall(node)) {
        const start = node.range[0];
        if (firstScheduleStart === null || start < firstScheduleStart) {
          firstScheduleStart = start;
        }
      }
    }
    forEachOwnAstChild(node, visit);
  };

  visit(statement);
  if (firstScheduleStart === null) return;
  for (const enterCall of enters) {
    if (enterCall.range[0] < firstScheduleStart) {
      context.report({ node: enterCall, messageId: "enterBeforeSchedule" });
    }
  }
}

function isRunEnterCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type !== "MemberExpression" || callee.computed || getPropertyName(callee) !== "enter") {
    return false;
  }
  const receiver = unwrapExpression(callee.object);
  return receiver.type === "Identifier" && receiver.name === "run";
}

function isScheduleCall(call: ESTree.CallExpression): boolean {
  const callee = unwrapExpression(call.callee);
  if (callee.type === "Identifier") {
    return callee.name === "scheduleOnce";
  }
  if (callee.type !== "MemberExpression" || callee.computed) return false;
  const property = getPropertyName(callee);
  if (property !== "schedule" && property !== "scheduleOnce") return false;
  const receiver = unwrapExpression(callee.object);
  return receiver.type === "Identifier" && receiver.name === "run";
}
