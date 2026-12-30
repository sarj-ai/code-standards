import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-unchecked-error-status-in-response.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const route = (body: string, prefix = ""): string =>
  `${prefix} export async function GET() { try { return Response.json(await load()); } catch (error) { ${body} } }`;
const answer = (status: string): string => `return Response.json({ error: "Failed" }, { headers, status: ${status} });`;
const reported = (call = "details(error)", fallback = "500") => [{ messageId: "uncheckedStatus", data: { call, fallback } }];

ruleTester().run("no-unchecked-error-status-in-response", rule, {
  valid: [
    { name: "a helper returns a checked status", code: route(answer("failureStatus(error)")) },
    { name: "the range is checked in place", code: route(`const status = details(error)?.status ?? 500; ${answer("status >= 400 && status < 600 ? status : 500")}`) },
    { name: "a second use of the status can be the check", code: route(`const status = details(error)?.status ?? 500; if (status < 400) throw error; ${answer("status")}`) },
    { name: "the description's status is compared", code: route(`const failure = details(error); if (failure && failure.status < 400) throw error; ${answer("failure?.status ?? 500")}`) },
    { name: "the description's response is read", code: route(`const failure = details(error); if (failure?.response.ok) throw error; ${answer("failure?.status ?? 500")}`) },
    { name: "the description is passed on", code: route(`const failure = details(error); assertFailure(failure); ${answer("failure?.status ?? 500")}`) },
    { name: "a guard sees the error first", code: route(`if (!isFailureReply(error)) throw error; ${answer("details(error)?.status ?? 500")}`) },
    { name: "the error's own status is typed by its class", code: route(answer("error instanceof HttpError ? (error.status ?? 502) : 502")) },
    { name: "a condition other than instanceof can be the check", code: route(answer("isFailureReply(error) ? (details(error)?.status ?? 500) : 500")) },
    { name: "the status is stored, not answered", code: route("report({ status: details(error)?.status ?? 500 }); throw error;") },
    { name: "the status is in the body", code: route('return Response.json({ status: details(error)?.status ?? 500 }, { status: 500 });') },
    { name: "the value describes a reply, not a caught error", code: "export function relay(reply) { return Response.json({}, { status: details(reply)?.status ?? 500 }); }" },
    { name: "the fallback is not a failure status", code: route(answer("details(error)?.status ?? 200")) },
    { name: "the fallback is not a literal", code: route(answer("details(error)?.status ?? DEFAULT_STATUS")) },
    { name: "a later spread can replace the status", code: route('return Response.json({}, { status: details(error)?.status ?? 500, ...options });') },
    { name: "a local Response is another type", code: route(answer("details(error)?.status ?? 500"), 'import { Response } from "./response";') },
    { name: "the caught error is replaced", code: route(`error = normalize(error); ${answer("details(error)?.status ?? 500")}`) },
    { name: "tests are skipped", code: route(answer("details(error)?.status ?? 500")), filename: "src/route.test.ts" },
    { name: "generated files are skipped", code: route(answer("details(error)?.status ?? 500")), filename: "src/generated/route.ts" },
  ],
  invalid: [
    { name: "reports the status of a described error", code: route(answer("details(error)?.status ?? 500")), errors: reported() },
    { name: "reports the || form and a method", code: route(answer("errors.details(error).status || 502")), errors: reported("errors.details(error)", "502") },
    { name: "follows a constant for the description", code: route(`const failure = details(error); ${answer("failure?.status ?? 500")}`), errors: reported() },
    { name: "follows a constant for the status", code: route(`const status = details(error)?.status ?? 500; return Response.json({}, { status });`), errors: reported() },
    { name: "a null check of the description is no range check", code: route(`const failure = details(error); const text = failure === null ? "Offline" : failure.statusText; return Response.json({ text }, { status: failure?.status ?? 500 });`), errors: reported() },
    { name: "reads both branches of instanceof", code: route(answer("error instanceof SyntaxError ? 400 : (details(error)?.status ?? 500)")), errors: reported() },
    { name: "an instanceof guard for another error is no range check", code: route(`if (error instanceof SyntaxError) { return badRequest(); } ${answer("details(error)?.status ?? 500")}`), errors: reported() },
    { name: "reports the constructor", code: route("return new Response(null, { status: details(error)?.status ?? 500 });"), errors: reported() },
    { name: "reports NextResponse", code: route("return NextResponse.json({}, { status: details(error)?.status ?? 500 });", 'import { NextResponse } from "next/server";'), errors: reported() },
    { name: "reports a type assertion", code: route(answer("(details(error) as Failure | null)?.status ?? 500")), errors: reported() },
  ],
});

it("answers 200 for an unreadable 200 reply until the status is checked", () => {
  const unreadable: { readonly status: number } | null = { status: 200 };

  expect(Response.json({ error: "Failed" }, { status: unreadable?.status ?? 500 }).ok).toBe(true);
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-unchecked-error-status-in-response"])).resolves.toBeGreaterThan(0);
});
