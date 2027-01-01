import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/fastify-error-handler-keeps-status.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester, withDefaults } from "./_tester.js";

const HEADER = 'import fastify, { errorCodes, type FastifyInstance } from "fastify"; import { ApiError, toReply } from "./errors.js";';
const server = (body: string, rest = ""): string => `${HEADER} const app = fastify(); app.setErrorHandler((error, request, reply) => { ${body} }); ${rest}`;
const OWN = "if (error instanceof ApiError) { reply.status(error.statusCode).send({ code: error.code }); return; }";
const FAIL = 'reply.status(500).send({ code: "internal_error" });';
const errors = [{ messageId: "keepStatus" as const, data: { status: "500" } }];

ruleTester().run("fastify-error-handler-keeps-status", rule, withDefaults({ filename: "src/server.ts" }, {
  valid: [
    { name: "the error's status is read", code: server(`${OWN} if (error.statusCode < 500) { reply.status(error.statusCode).send({}); return; } ${FAIL}`) },
    { name: "the error's code is read", code: server(`if (error.code?.startsWith("FST_ERR_")) { reply.send(error); return; } ${FAIL}`) },
    { name: "schema validation is checked", code: server(`if (error.validation) { reply.status(400).send({}); return; } ${FAIL}`) },
    { name: "the error's text is the check", code: server(`if (error.message.includes("body")) { reply.status(400).send({}); return; } ${FAIL}`) },
    { name: "a schema reads the error", code: server(`const known = RequestError.safeParse(error); if (known.success) { reply.status(known.data.statusCode).send({}); return; } ${FAIL}`) },
    { name: "an imported function reads the error", code: server(`const known = toReply(error); if (known) { reply.status(known.status).send({}); return; } ${FAIL}`) },
    { name: "a local function reads the status", code: server(`if (isInvalid(error)) { reply.status(400).send({}); return; } ${FAIL}`, "function isInvalid(error) { return error.statusCode < 500; }") },
    { name: "a copy of the error is read", code: server(`const failure = error; if (failure.statusCode < 500) { reply.send(failure); return; } ${FAIL}`) },
    { name: "a Fastify error class is checked", code: server(`if (error instanceof errorCodes.FST_ERR_CTP_BODY_TOO_LARGE) { reply.status(413).send({}); return; } ${FAIL}`) },
    { name: "a built-in error class is checked", code: server(`if (error instanceof SyntaxError) { reply.status(400).send({}); return; } ${FAIL}`) },
    { name: "the status is read outside the instanceof branch", code: server(`if (!(error instanceof ApiError)) request.log.error(error); if (error.statusCode < 500) { reply.send(error); return; } ${FAIL}`) },
    { name: "another error is narrowed, not this one", code: server(`if (request.cause instanceof ApiError) { reply.status(error.statusCode).send({}); return; } ${FAIL}`) },
    { name: "only the application's error becomes a 503", code: server("if (error instanceof ApiError) { reply.status(503).send({}); return; } reply.send(error);") },
    { name: "the failure has no fixed server error", code: server("request.log.error(error); reply.status(400).send({});") },
    { name: "another framework's handler", code: `${HEADER} const app = other(); app.setErrorHandler((error, request, reply) => { ${FAIL} });` },
    { name: "a handler from another file", code: `${HEADER} const app = fastify(); app.setErrorHandler(toReply);` },
    { name: "no route has a body", code: `${HEADER} export function create() { const app = fastify(); app.addHook("onRequest", trace); app.get("/", show); app.setErrorHandler((_e, _r, reply) => { ${FAIL} }); return app; }` },
    { name: "tests are skipped", code: server(FAIL), filename: "test/server.test.ts" },
  ],
  invalid: [
    { name: "only the application's class is known", code: server(`${OWN} request.log.error({ err: error }, "failed"); ${FAIL}`), errors },
    { name: "the error is not used", code: `${HEADER} const app = fastify(); app.setErrorHandler((_error, _request, reply) => ${FAIL.slice(0, -1)});`, errors },
    { name: "the error's text is logged and sent", code: server(`console.error(error.message); captureException(error); reply.code(500).send({ error: error.message });`), errors },
    { name: "a class of this file", code: server(`${OWN.replaceAll("ApiError", "LocalError")} ${FAIL}`, "class LocalError extends Error {}"), errors },
    { name: "a class of another library", code: server(`if (error instanceof z.ZodError) { reply.status(400).send(error.issues); return; } ${FAIL}`).replace("import fastify", 'import { z } from "zod"; import fastify'), errors },
    { name: "instanceof Error tells nothing", code: server(`if (error instanceof Error) request.log.error(error.stack); ${FAIL}`), errors },
    { name: "the 500 comes first", code: server(`if (!(error instanceof ApiError)) { ${FAIL} return; } reply.status(error.statusCode).send({});`), errors },
    { name: "the 500 is the else branch", code: server(`if (error instanceof ApiError) reply.status(error.statusCode).send({}); else { ${FAIL} }`), errors },
    { name: "a conjunction narrows the error", code: server(`if (error instanceof ApiError && error.statusCode < 500) { reply.status(error.statusCode).send({}); return; } ${FAIL}`), errors },
    { name: "the status follows other reply calls", code: server(`return reply.header("x-id", request.id).status(500).send({});`), errors },
    { name: "the status is a constant", code: server("reply.status(FAILED).send({});").replace("const app", "const FAILED = 500; const app"), errors: [{ messageId: "keepStatus", data: { status: "FAILED" } }] },
    { name: "a local function maps only the application's errors", code: server(`const mapped = map(error); if (mapped instanceof ApiError) { reply.status(mapped.statusCode).send({}); return; } request.log.error({ err: mapped }); ${FAIL}`, 'function map(error) { if (error instanceof NotFound) return new ApiError(404, error.message); return error; } class NotFound extends Error {}'), errors },
    { name: "a named handler on a plugin's scope", code: `${HEADER} function fail(error, request, reply) { ${OWN} ${FAIL} } export function routes(scope: FastifyInstance) { scope.setErrorHandler(fail); }`, errors },
    { name: "a GET route is validated by a schema", code: server(FAIL, 'app.get("/", { schema }, show);'), errors },
    { name: "another route has a body", code: server(FAIL, 'app.get("/", show); app.post("/", create);'), errors },
    { name: "routes are added elsewhere", code: server(FAIL, 'app.get("/", show); addRoutes(app);'), errors },
  ],
}));

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["fastify-error-handler-keeps-status"])).resolves.toBeGreaterThan(0);
});
