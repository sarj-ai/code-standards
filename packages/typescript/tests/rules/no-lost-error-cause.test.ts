import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-lost-error-cause.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const caught = (body: string, work = "return await load();") =>
  `async function read() { try { ${work} } catch (error) { ${body} } }`;
const accepted = (name: string, code: string, filename = "src/read.ts") => ({ name, filename, code });
const lost = (name: string, code: string, ...names: readonly string[]) => ({
  name,
  filename: "src/read.ts",
  code,
  errors: names.map((found) => ({ messageId: "lostCause", data: { name: found } })),
});
const answered = (parse: string, check = 'if (!parsed.success) throw new StoreError("Unexpected reply"); return parsed.data;') =>
  `async function read(response: Response) { ${parse} ${check} }`;
const PARSE = "const parsed = Reply.safeParse(await response.json());";
const refused = (name: string, code: string, found = "StoreError", messageId: "lostIssues" | "lostIssuesBuiltIn" = "lostIssues") => ({
  name,
  filename: "src/read.ts",
  code,
  errors: [{ messageId, data: { name: found, result: "parsed" } }],
});

ruleTester().run("no-lost-error-cause", rule, {
  valid: [
    accepted("a direct failure code", caught("throw new StoreError(error.code === 'ENOENT' ? 'ENOENT' : 'unavailable');")),
    accepted("a stored code passed to a failure handler", caught(`
      const code = error instanceof Error && error.name === "TimeoutError" ? "endpoint_timeout" : "unreachable";
      return fail(new StoreError(code, { host }));
    `)),
    accepted("a stored test and code", caught(`
      const expired = error instanceof Error && error.name === "TimeoutError";
      const reason = expired ? "body_timeout" : "body_read";
      throw new StoreError(reason);
    `)),
    accepted("a timeout code chosen for each phase", `async function read() {
      const signal = AbortSignal.timeout(500);
      try { return await load(signal); } catch (error) {
        const timedOut = signal.aborted || (error instanceof Error && error.name === "TimeoutError");
        if (response) throw new StoreError(provider, timedOut ? "body_timeout" : "body_read");
        throw new StoreError(provider, timedOut ? "timeout" : "transport");
      }
    }`),
    accepted("an explicit signal parameter", `async function read(signal: AbortSignal) {
      try { return await load(signal); } catch (error) {
        const stopped = signal.aborted || error.name === "AbortError";
        throw new StoreError(stopped ? "abort" : "transport");
      }
    }`),
    accepted("a cause", caught("throw new StoreError('unavailable', { cause: error });")),
    accepted("the error as an argument", caught("throw new StoreError(error);")),
    accepted("a field of the error", caught("throw new StoreError(error.code);")),
    accepted("a cause made from the error", caught("const cause = toError(error); throw new StoreError('unavailable', { cause });")),
    accepted("a cause attached afterwards", caught("const failure = new StoreError(); failure.cause = error; throw failure;")),
    accepted("a cause attached around the new error", caught("throw Object.assign(new StoreError(), { cause: error });")),
    accepted("one error with two causes", caught("throw new StoreError({ cause: new RetryError({ cause: error }) });")),
    accepted("a rethrow", caught("await rollBack(); throw error;")),
    accepted("a logged error", caught("log.error({ error }, 'failed'); throw new StoreError();")),
    accepted("a logged message", caught("console.error(error.message); throw new StoreError();")),
    accepted("a logged alias", caught("const reason = error instanceof Error ? error.message : 'unknown'; log.warn(reason); throw new StoreError();")),
    accepted("a report in a condition", caught("if (enabled) { report(error); } throw new StoreError();")),
    accepted("a report from a callback", caught("after(() => report(error)); throw new StoreError();")),
    accepted("an awaited report", caught("await recordFailure(id, error); throw new StoreError();")),
    accepted("a stored error", caught("this.lastFailure = error; throw new StoreError();")),
    accepted("a predicate", caught("if (isConflict(error)) throw new ConflictError(); throw error;")),
    accepted("a class", caught("if (error instanceof LimitError) { throw new TooLargeError(); } throw error;")),
    accepted("a code", caught("if (error.code === 'ENOENT') throw new MissingError(); throw error;")),
    accepted("a code in a variable", caught("const code = codeOf(error); if (code === 412) throw new ConflictError(); throw error;")),
    accepted("two codes", caught("if (error.code === 1 || error.code === 2) throw new ConflictError(); throw error;")),
    accepted("a class and a code", caught("if (error instanceof Error && error.name === 'NotFound') throw new MissingError(); throw error;")),
    accepted("a case", caught("switch (error.code) { case 412: throw new ConflictError(); default: throw error; }")),
    accepted("a case of a true switch", caught("switch (true) { case error instanceof LimitError: throw new TooLargeError(); default: throw error; }")),
    accepted("a predicate in a conditional", caught("throw isConflict(error) ? new ConflictError() : error;")),
    accepted("everything else thrown before", caught("if (!isConflict(error)) throw error; throw new ConflictError();")),
    accepted("everything else thrown in a case", caught("switch (step) { case 1: if (!isConflict(error)) throw error; throw new ConflictError(); default: throw error; }")),
    accepted("the else branch of a denial", caught("if (error.code !== 412) { throw error; } else { throw new ConflictError(); }")),
    accepted("a code or a sign of the same failure", caught("if (isConflict(error) || current.version !== version) throw new ConflictError(); throw error;")),
    accepted("the same error as in the try", caught("throw new InvalidError('text');", "if (value.length > 9) throw new InvalidError('text'); return JSON.parse(value);")),
    accepted("an abort", caught("if (signal.aborted) throw new StoppedError(); throw error;")),
    accepted("a timeout", caught("if (timedOut) throw new SlowError(); throw error;")),
    accepted("a value that is no error", caught("throw error instanceof Error ? error : new UnknownError(String(error));")),
    accepted("a value that is no error, as a built-in error", caught("const cause = error instanceof Error ? error : new Error(String(error)); throw new StoreError({ cause });")),
    accepted("a value that is no error, by Error.isError", caught("if (!Error.isError(error)) throw new UnknownError(String(error)); throw error;")),
    accepted("a pure check", caught("throw new InvalidError();", "return Schema.parse(value);")),
    accepted("a body that is not JSON", caught("throw new InvalidError();", "return JSON.parse(await response.text());")),
    accepted("own errors that are rethrown", caught("if (error instanceof LimitError) throw error; throw new InvalidError();", "if (value.length > 9) throw new LimitError(); return JSON.parse(value);")),
    accepted("work in a nested try that handles it", caught("throw new InvalidError();", "try { await load(); } catch { retry(); } return JSON.parse(value);")),
    accepted("work in a callback", caught("throw new InvalidError();", "register(async () => { await load(); });")),
    accepted("a built-in error that is thrown", "async function read() { try { await load(); } catch { throw new Error('failed'); } }"),
    accepted("an error for later", caught("return () => { throw new StoreError(); };")),
    accepted("no error", caught("return new Map();")),
    accepted("a response", caught("throw new Response('Not found', { status: 404 });")),
    accepted("an error without a cause parameter", caught("throw new DOMException('Stopped', 'AbortError');")),
    accepted("a call that shows a text", caught("setError('failed'); throw error;")),
    accepted("a report that nobody waits for", caught("void report(error); throw new StoreError();")),
    accepted("a report before a break", caught("switch (step) { case 1: log.warn({ error }); break; } throw new StoreError();")),
    accepted("a pure check whose message goes elsewhere", caught("message = error.message; throw new InvalidError();", "return JSON.parse(value);")),
    accepted("a pure check that quotes the message", caught("throw new ConfigError(`Invalid port: ${error.message}`);", "return Schema.parse(value);")),
    accepted("a rethrow behind a new error", caught("controller.abort(new StoppedError()); throw error;")),
    accepted("a rethrow behind a new error in a branch", caught("if (running) { controller.abort(new StoppedError()); } throw error;")),
    accepted("a deadline that has passed", caught("if (performance.now() >= deadline) throw new SlowError(); throw error;")),
    accepted("a named timeout", caught("if (error.name === 'TimeoutError') throw new SlowError(); throw error;")),
    accepted("a numeric code", caught("const timeoutCode = error.code; if (timeoutCode === 23) throw new SlowError(); throw error;")),
    accepted("a report whose number the new error shows", caught("const eventId = Sentry.captureException(error); throw new PublicError(`Reference: ${eventId}`);")),
    accepted("a report whose result is stored", caught("const reported = await report(error); if (!reported) count(); throw new StoreError();")),
    ...["state.cancelled", "canceled", "client.closed", "isStopped()", "disposed", "superseded"].map((state) =>
      accepted(`work that is over: ${state}`, caught(`if (${state}) throw new StoppedError(); throw error;`))),
    accepted("an asynchronous pure check", caught("throw new InvalidError(error.message);", "await Schema.parseAsync(value); return await Schema.safeParseAsync(value);")),
    accepted("a question about a file", caught("throw new InvalidError();", "return { found: existsSync(path), config: JSON.parse(text) };")),
    accepted("an unpacked value", caught("throw new InvalidError();", "return [gunzipSync(value), inflateRawSync(value), brotliDecompressSync(value)];")),
    accepted("a schema error as the cause", answered(PARSE, "if (!parsed.success) throw new StoreError('Unexpected reply', { cause: parsed.error }); return parsed.data;")),
    accepted("a schema error in the message", answered(PARSE, "if (!parsed.success) throw new StoreError(z.prettifyError(parsed.error)); return parsed.data;")),
    accepted("a logged schema error", answered(PARSE, "if (!parsed.success) { log.warn({ issues: parsed.error.issues }); throw new StoreError(); } return parsed.data;")),
    accepted("a schema result that a helper receives", answered(PARSE, "report(parsed); if (!parsed.success) throw new StoreError(); return parsed.data;")),
    accepted("a throw after an accepted answer", answered(PARSE, "if (parsed.success) throw new StoreError('Unexpected success'); return null;")),
    accepted("a throw behind an exit for a refused answer", answered(PARSE, "if (!parsed.success) return null; throw new StoreError(parsed.data.reason);")),
    accepted("a throw that may have another reason", answered(PARSE, "if (!parsed.success || parsed.data.id !== id) throw new StoreError(); return parsed.data;")),
    accepted("a throw for another result", answered(`${PARSE} const other = Reply.safeParse(input);`, "if (!other.success) throw new StoreError(); return parsed.data;")),
    accepted("a throw in a callback", answered(PARSE, "if (!parsed.success) return () => { throw new StoreError(); }; return parsed.data;")),
    accepted("a redirect for a refused answer", answered(PARSE, "if (!parsed.success) throw new PermanentRedirect('/login'); return parsed.data;")),
    accepted("a helper that makes a status answer", answered(PARSE, "if (!parsed.success) throw badGateway('Unexpected reply'); return parsed.data;")),
    accepted("a refused answer that a local catch takes", answered("", `try { ${PARSE} if (!parsed.success) throw new StoreError(); return parsed.data; } catch { return null; }`)),
    accepted("a refused error reply in a catch that keeps the error", answered("", `try { return await load(); } catch (error) { log.warn(error); ${PARSE} if (!parsed.success) throw new StoreError(); return parsed.data; }`)),
    accepted("a result that can change", answered("let parsed = Reply.safeParse(await response.json()); parsed = repair(parsed.data);")),
    ...["request.json()", "req.json()", "nextRequest.json()", "c.req.json()"].map((body) =>
      accepted(`the caller's body: ${body}`, `async function read(c, req: Response, nextRequest: Response) { const request = await c.open(); const parsed = Reply.safeParse(await ${body}); if (!parsed.success) throw new StoreError(); return parsed.data; }`)),
    accepted("a body of an unknown parameter", "async function read(input) { const parsed = Reply.safeParse(await input.json()); if (!parsed.success) throw new StoreError(); return parsed.data; }"),
    accepted("an error-body parser with an early throw", answered(PARSE, "if (!parsed.success) throw new Error('HTTP'); throw new Error(parsed.data.message);")),
    accepted("a compound failed-status guard with &&", answered("", `if (!response.ok && response.status !== 404) { ${PARSE} if (!parsed.success) throw new Error('HTTP'); return parsed.data; }`)),
    accepted("a compound failed-status guard with ||", answered("", `if (response.status === 400 || response.status === 422) { ${PARSE} if (!parsed.success) throw new Error('HTTP'); return parsed.data; }`)),
    accepted("a status range guard before throw", answered("", `if (response.status >= 200 && response.status < 300) return await response.text(); ${PARSE} if (!parsed.success) throw new Error('HTTP'); return parsed.data;`)),
    accepted("a failed status switch branch", answered("", `switch (response.status) { case 400: { ${PARSE} if (!parsed.success) throw new Error('HTTP'); return parsed.data; } default: return null; }`)),
    accepted("an unrelated backup fetch throw inside refusal", answered(PARSE, "if (!parsed.success) { const backup = await fetch(url); if (!backup.ok) throw new Error('Backup failed'); return null; } return parsed.data;")),
    accepted("a second fallback schema that keeps its own error", answered("const body: unknown = await response.json(); const parsed = Reply.safeParse(body); if (parsed.success) return parsed.data; const v1 = Fallback.safeParse(body); if (v1.success) return v1.data;", "throw new Error(z.prettifyError(v1.error));")),
    accepted("a body of a parameter with another type", "async function read(input: Upload) { const parsed = Reply.safeParse(await input.json()); if (!parsed.success) throw new StoreError(); return parsed.data; }"),
    accepted("a body of something that was not awaited", "async function read() { const file = Bun.file('a.json'); const parsed = Reply.safeParse(await file.json()); if (!parsed.success) throw new StoreError(); return parsed.data; }"),
    ...["process.env", "JSON.parse(readFileSync(path, 'utf8'))", "value", "json()", "response.json(value)", "await response.text()"].map((input) =>
      accepted(`a value that is no fetched JSON: ${input}`, answered(`const parsed = Reply.safeParse(${input});`))),
    accepted("a body or something else", answered("let body = await response.json(); if (cached) body = input; const parsed = Reply.safeParse(body);")),
    ...["Reply.safeParse(response.ok ? await response.json() : null)", "Reply.safeParse(response.ok ? await response.json() : {})"].map((parse) =>
      accepted(`nothing for a failed status: ${parse}`, answered(`const parsed = ${parse};`))),
    accepted("no body for a failed status", answered("let body: unknown = null; if (response.ok) { body = await response.json(); } const parsed = Reply.safeParse(body);")),
    accepted("no body for a failed status in a switch", answered("let body: unknown = null; switch (response.status) { case 200: body = await response.json(); break; default: break; } const parsed = Reply.safeParse(body);")),
    accepted("a shadowed Response parameter type", "interface Response { json(): Promise<unknown>; } async function read(entry: Response) { const parsed = Reply.safeParse(await entry.json()); if (!parsed.success) throw new Error('Corrupt cache'); return parsed.data; }"),
    accepted("a schema fallback that already passes a cause", answered("const body: unknown = await response.json(); const v2 = V2.safeParse(body); if (v2.success) return v2.data; const v1 = V1.safeParse(body);", "if (!v1.success) throw new Error('Unexpected reply', { cause: v1.error }); return v1.data;")),
    accepted("a throw with spread options", answered(PARSE, "if (!parsed.success) throw new Error('Unexpected reply', { ...options }); return parsed.data;")),
    accepted("an unrelated throw in a later if after a success guard", answered(PARSE, "if (parsed.success) return parsed.data; const backup = await loadBackup(); if (!backup.ok) throw new Error('Backup failed'); return backup;")),
    accepted("an unrelated throw in a later switch after a success guard", answered(PARSE, "if (parsed.success) return parsed.data; switch (mode) { case 1: throw new Error('Backup failed'); default: return null; }")),
    accepted("an error-body parser inside !response.ok", answered("", "if (!response.ok) { const body = ErrorBody.safeParse(await response.json().catch(() => null)); if (!body.success) throw new Error('HTTP failed'); throw new Error(body.data.message); }")),
    accepted("an error-body parser inside response.ok === false", answered("", "if (response.ok === false) { const body = ErrorBody.safeParse(await response.json().catch(() => null)); if (!body.success) throw new Error('HTTP failed'); }")),
    accepted("an error-body parser in the else branch of response.ok", answered("", "if (response.ok) { return await response.json(); } else { const body = ErrorBody.safeParse(await response.json().catch(() => null)); if (!body.success) throw new Error('HTTP failed'); }")),
    accepted("an error-body parser after an ok return guard", answered("", "if (response.ok) return await response.json(); const body = ErrorBody.safeParse(await response.json().catch(() => null)); if (!body.success) throw new Error('HTTP failed');")),
    accepted("an error-body parser whose success branch also throws", answered("", "const body = ErrorBody.safeParse(await response.json().catch(() => null)); if (body.success) throw new Error(body.data.message); throw new Error('HTTP failed');")),
    accepted("an error-body parser where both if/else branches throw", answered("", "const body = ErrorBody.safeParse(await response.json().catch(() => null)); if (body.success) { throw new Error(body.data.message); } else { throw new Error('HTTP failed'); }")),
    accepted("a nested !response.ok throw inside a refusal branch", answered("const parsed = Reply.safeParse(await response.json().catch(() => null));", "if (!parsed.success) { if (!response.ok) throw new Error('Upstream HTTP'); return null; } return parsed.data;")),
    accepted("a nested response.status >= 400 throw inside a refusal branch", answered("const parsed = Reply.safeParse(await response.json().catch(() => null));", "if (!parsed.success) { if (response.status >= 400) throw new Error('Upstream HTTP'); return null; } return parsed.data;")),
    accepted("a nested response.status !== 200 throw inside a refusal branch", answered("const parsed = Reply.safeParse(await response.json().catch(() => null));", "if (!parsed.success) { if (response.status !== 200) throw new Error('Upstream HTTP'); return null; } return parsed.data;")),
    accepted("a body of a second name for an answer", answered("const first = await load(); const second = first; const parsed = Reply.safeParse(await second.json());")),
    accepted("a body of an awaited variable", answered("const input = await open; const parsed = Reply.safeParse(await input.json());")),
    accepted("a body of a parameter that may be replaced", "async function read(input) { if (input === null) input = await load(); const parsed = Reply.safeParse(await input.json()); if (!parsed.success) throw new StoreError(); return parsed.data; }"),
    accepted("a body behind three variables", answered("const a = await response.json(); const b = a; const d = b; const parsed = Reply.safeParse(d);")),
    accepted("a parse that throws by itself", answered("const parsed = Reply.parse(await response.json());")),
    accepted("a refused answer in a test", answered(PARSE), "src/read.test.ts"),
    accepted("a test", caught("throw new StoreError();"), "src/read.test.ts"),
  ],
  invalid: [
    ...[
      "const timedOut = timeoutMs > 0;",
      "const timedOut = error instanceof Error;",
      "const timedOut = !!error;",
      "const timedOut = error.name === 'Error';",
      "const timedOut = error.name !== 'TimeoutError';",
      "const timedOut = error.message === 'timeout';",
      "const timedOut = error.code === setting;",
      "const signal = { aborted: true }; const timedOut = signal.aborted || error.name === 'TimeoutError';",
      "const AbortSignal = fake; const signal = AbortSignal.timeout(500); const timedOut = signal.aborted || error.name === 'TimeoutError';",
      "const timedOut = ({ aborted: true }).aborted || error.name === 'TimeoutError';",
      "const timedOut = enabled || error.name === 'TimeoutError';",
      "const timedOut = enabled && error.name === 'TimeoutError';",
      "class Error extends globalThis.Error {} const timedOut = error instanceof Error && error.name === 'TimeoutError';",
      "const timedOut = other instanceof Error && error.name === 'TimeoutError';",
      "const timedOut = other.name === 'TimeoutError';",
      "let timedOut = error.name === 'TimeoutError'; timedOut = true;",
      "error = other; const timedOut = error.name === 'TimeoutError';",
    ].map((setup) => lost(`a code decided by an unreliable test: ${setup}`,
      caught(`${setup} throw new StoreError(timedOut ? 'timeout' : 'transport');`), "StoreError")),
    lost("a discarded classification", caught(`
      const expired = error instanceof Error && error.name === "TimeoutError";
      const reason = expired ? "body_timeout" : "body_read";
      throw new StoreError(reason === "body_timeout" ? "unknown" : "unknown");
    `), "StoreError"),
    lost("a reassigned code", caught(`
      let code = error.name === "TimeoutError" ? "timeout" : "unavailable";
      code = "unavailable";
      throw new StoreError(code);
    `), "StoreError"),
    lost("a second alias of a code", caught(`
      const code = error.name === "TimeoutError" ? "timeout" : "unavailable";
      const alias = code;
      throw new StoreError(alias);
    `), "StoreError"),
    lost("a code from another error", `async function read(error: Error) {
      const code = error.name === "TimeoutError" ? "timeout" : "unavailable";
      try { return await load(); } catch (error) { throw new StoreError(code); }
    }`, "StoreError"),
    lost("a shadowed catch parameter", caught("{ const error = other; throw new StoreError(error.code === 'ENOENT' ? 'ENOENT' : 'read'); }"), "StoreError"),
    lost("one code", caught("throw new StoreError(error.code === 'ENOENT' ? 'ENOENT' : 'ENOENT');"), "StoreError"),
    lost("the same code in capitals", caught("throw new StoreError(error.name === 'TimeoutError' ? 'timeout' : 'TIMEOUT');"), "StoreError"),
    lost("a reversed timeout", caught("throw new StoreError(error.name === 'TimeoutError' ? 'not_timeout' : 'timeout');"), "StoreError"),
    lost("two timeout phases", caught("throw new StoreError(error.name === 'TimeoutError' ? 'timeout' : 'body_timeout');"), "StoreError"),
    lost("an empty code", caught("throw new StoreError(error.code === 'ENOENT' ? 'ENOENT' : '');"), "StoreError"),
    lost("a message", caught("throw new StoreError(error.code === 'ENOENT' ? 'ENOENT' : 'Read failed');"), "StoreError"),
    lost("severity levels", caught("throw new StoreError(error.name === 'TimeoutError' ? 'warn' : 'error');"), "StoreError"),
    lost("unrelated labels", caught("throw new StoreError(error.code === 'ENOENT' ? 'Failed' : 'Unavailable');"), "StoreError"),
    lost("a partial match", caught("throw new StoreError(error.name === 'TimeoutError' ? 'nottimeout' : 'read');"), "StoreError"),
    lost("a missing file cannot explain an abort", `async function read(signal: AbortSignal) {
      try { return await load(signal); } catch (error) {
        const missing = signal.aborted || error.code === "ENOENT";
        throw new StoreError(missing ? "ENOENT" : "read");
      }
    }`, "StoreError"),
    lost("a copied message alongside a code", caught("throw new StoreError(error.message, error.code === 'ENOENT' ? 'ENOENT' : 'read');"), "StoreError"),
    lost("a qualified built-in", caught("throw new globalThis.Error('failed', error.code === 'ENOENT' ? 'ENOENT' : 'read');"), "globalThis.Error"),
    lost("a built-in message", caught("reject(new Error(error.code === 'ENOENT' ? 'ENOENT' : 'read'));"), "Error"),
    lost("a factory", caught("throw makeError(error.code === 'ENOENT' ? 'ENOENT' : 'read');"), "makeError"),
    lost("an awaited call", caught("throw new StoreError('unavailable');"), "StoreError"),
    lost("a catch without a binding", "async function read() { try { return await load(); } catch { throw new StoreError(); } }", "StoreError"),
    lost("a member class", caught("throw new errors.StoreError();"), "errors.StoreError"),
    lost("a thrown class with another name", caught("throw new StoreFailure();"), "StoreFailure"),
    lost("a thrown factory", caught("throw createStoreError('unavailable');"), "createStoreError"),
    lost("a local class with another name", "class StoreFailure extends Error {} async function read() { try { await load(); } catch { reject(new StoreFailure()); } }", "StoreFailure"),
    lost("a shadowed built-in", "import { Error } from './errors.js'; async function read() { try { await load(); } catch { throw new Error('failed'); } }", "Error"),
    lost("a rejection", caught("reject(new Error('failed'));"), "Error"),
    lost("a stream error", caught("controller.error(new StoreError());"), "StoreError"),
    lost("an error for a variable", caught("discard = new Error('Rollback failed');", "await undo();"), "Error"),
    lost("a returned error", caught("return { ok: false, error: new StoreError() };"), "StoreError"),
    lost("a built-in error in a conditional", caught("throw retried ? new Error('twice') : new Error('once');"), "Error", "Error"),
    lost("the message", caught("throw new ChatError('network', error instanceof Error ? error.message : 'broke off');", "return await response.text();"), "ChatError"),
    lost("the message from a variable", caught("const message = error instanceof Error ? error.message : 'broke off'; throw new ChatError(message);", "return await response.text();"), "ChatError"),
    lost("a destructured message", caught("const { message } = error; throw new ChatError(message);", "return await response.text();"), "ChatError"),
    lost("the message from a helper", caught("throw new ChatError(getErrorMessage(error));", "return await response.text();"), "ChatError"),
    lost("the message as the cause", caught("throw new ChatError('network', { cause: error.message });", "return await response.text();"), "ChatError"),
    lost("the error as text", caught("throw new ChatError(`Failed: ${error}`, 'Failed: ' + error, String(error), error.toString());", "return await response.text();"), "ChatError"),
    lost("a stored message", caught("this.message = error.message; throw new StoreError();"), "StoreError"),
    lost("a stored message from a helper", caught("message = getErrorMessage(error); throw new StoreError();"), "StoreError"),
    lost("an answer about the error", caught("throw new StoreError(isTimeout(error) ? 'slow' : 'unavailable');"), "StoreError"),
    lost("an answer in a variable", caught("const slow = isTimeout(error); throw new StoreError(slow);"), "StoreError"),
    lost("a comparison", caught("const known = error instanceof StoreError; throw new StoreError(known);"), "StoreError"),
    lost("a question about a field", caught("throw new StoreError(error.code ? 'coded' : 'plain', error.code && 'coded', !error.code);"), "StoreError"),
    lost("a discarded error", caught("void error; throw new StoreError();"), "StoreError"),
    lost("a denial that does not end the catch", caught("if (!isConflict(error)) { retry(); } throw new StoreError();"), "StoreError"),
    lost("a logged answer", caught("log.warn(isConflict(error)); throw new StoreError();"), "StoreError"),
    lost("a logged comparison", caught("log.warn({ known: error instanceof Error }); throw new StoreError();"), "StoreError"),
    lost("a rethrow in one branch only", caught("controller.abort(new StoppedError()); if (fatal) throw error;"), "StoppedError"),
    lost("a rethrow that a branch with the new error never reaches", caught("if (running) { reject(new StoppedError()); return; } throw error;"), "StoppedError"),
    lost("a rethrow before the new error", caught("if (fatal) { throw error; } reject(new StoppedError());"), "StoppedError"),
    lost("a timeout setting", caught("if (timeoutMs > 0) throw new SlowError(); throw error;"), "SlowError"),
    lost("a missing timeout setting", caught("if (timeoutMs === undefined) throw new SlowError(); throw error;"), "SlowError"),
    lost("a stored report in a branch that ends", caught("if (known) { const id = report(error); return id; } throw new StoreError();"), "StoreError"),
    lost("a stored text", caught("const text = describe(error.message); throw new StoreError();"), "StoreError"),
    lost("a stored copy", caught("const cause = error; throw new StoreError();"), "StoreError"),
    lost("a word that only contains closed", caught("if (disclosed) throw new StoreError(); throw error;"), "StoreError"),
    lost("a value that is awaited", caught("throw new StoreError();", "return await pending;"), "StoreError"),
    lost("a log line without the error", caught("log.warn({ id }, 'failed'); throw new StoreError();"), "StoreError"),
    lost("a log line in another branch", caught("if (known) { log.warn({ error }); } else { throw new StoreError(); }"), "StoreError"),
    lost("a log line in a branch that ends", caught("if (known) { log.warn({ error }); return null; } throw new StoreError();"), "StoreError"),
    lost("a log line in another case", caught("switch (step) { case 1: log.warn({ error }); break; default: throw new StoreError(); }"), "StoreError"),
    lost("a log line in a case that ends", caught("switch (step) { case 1: log.warn({ error }); return null; } throw new StoreError();"), "StoreError"),
    lost("everything but a known class", caught("if (error instanceof StoreError) throw error; throw new StoreError('unavailable');"), "StoreError"),
    lost("the else branch of a predicate", caught("if (isConflict(error)) { throw error; } else { throw new StoreError(); }"), "StoreError"),
    lost("a denial", caught("if (!isConflict(error)) throw new StoreError(); throw error;"), "StoreError"),
    lost("a denied abort", caught("if (!signal.aborted) throw new StoreError(); throw error;"), "StoreError"),
    lost("the default case", caught("switch (error.code) { case 412: throw error; default: throw new StoreError(); }"), "StoreError"),
    lost("any error", caught("if (error instanceof Error) throw new StoreError(); throw error;"), "StoreError"),
    lost("any object", caught("if (typeof error === 'object' && error !== null && 'code' in error) throw new StoreError(); throw error;"), "StoreError"),
    lost("any value", caught("if (error) throw new StoreError(); throw null;"), "StoreError"),
    lost("a condition about something else", caught("if (retried) throw new StoreError(); throw error;"), "StoreError"),
    lost("own errors", caught("throw new StoreError();", "if (value.length > 9) throw new LimitError(); return JSON.parse(value);"), "StoreError"),
    lost("own built-in errors behind a rethrow", caught("if (error instanceof StoreError) throw error; throw new StoreError();", "if (value.length > 9) throw new Error('too long'); return value;"), "StoreError"),
    lost("work and a body", caught("throw new StoreError();", "return await (await fetch(url)).json();"), "StoreError"),
    lost("a stream", caught("throw new StoreError();", "for await (const part of parts) show(part);"), "StoreError"),
    lost("a file", caught("throw new StoreError();", "return readFileSync(path);"), "StoreError"),
    lost("work in a nested catch", caught("throw new StoreError();", "try { parse(); } catch { await load(); }"), "StoreError"),
    lost("work in a nested try that only cleans up", caught("throw new StoreError();", "try { await load(); } finally { close(); }"), "StoreError"),
    refused("a refused answer", answered(PARSE)),
    refused("a refused answer as a built-in error", answered(PARSE, "if (!parsed.success) throw new Error('Unexpected reply'); return parsed.data;"), "Error", "lostIssuesBuiltIn"),
    refused("a refused answer as a built-in TypeError", answered(PARSE, "if (!parsed.success) throw new TypeError('Unexpected reply'); return parsed.data;"), "TypeError", "lostIssuesBuiltIn"),
    refused("a refused answer as a shadowed Error class", `import { Error } from './errors.js'; ${answered(PARSE, "if (!parsed.success) throw new Error('Unexpected reply'); return parsed.data;")}`, "Error", "lostIssues"),
    refused("a refused answer checked with optional chaining", answered(PARSE, "if (!parsed?.success) throw new Error('Unexpected reply'); return parsed.data;"), "Error", "lostIssuesBuiltIn"),
    refused("a refused answer read through a type assertion", answered(PARSE, "if (!parsed.success) throw new Error('Unexpected reply'); return (parsed as typeof parsed).data.id;"), "Error", "lostIssuesBuiltIn"),
    refused("a refused answer read through a non-null assertion", answered(PARSE, "if (!parsed.success) throw new Error('Unexpected reply'); return parsed!.data.id;"), "Error", "lostIssuesBuiltIn"),
    refused("a refused answer thrown through a cast factory", answered(PARSE, "if (!parsed.success) throw createStoreError('Unexpected reply') as Error; return parsed.data;"), "createStoreError"),
    refused("a refused answer thrown through a cast class", answered(PARSE, "if (!parsed.success) throw new StoreFailure('Unexpected reply') as Error; return parsed.data;"), "StoreFailure"),
    refused("a refused answer after an !response.ok guard", answered(`if (!response.ok) throw new Error('HTTP'); ${PARSE}`, "if (!parsed.success) throw new StoreError(); return parsed.data;")),
    refused("a refused answer inside an ok response branch", answered("", `if (response.ok) { ${PARSE} if (!parsed.success) throw new StoreError(); return parsed.data; }`)),
    refused("a refused answer inside a 200 status branch", answered("", `if (response.status === 200) { ${PARSE} if (!parsed.success) throw new StoreError(); return parsed.data; }`)),
    refused("a refused answer on a 202 reply after a 200 early return", answered("", `if (response.status === 200) return await response.blob(); if (response.status !== 202) throw new Error('HTTP'); ${PARSE} if (!parsed.success) throw new Error('Unexpected reply'); return parsed.data;`), "Error", "lostIssuesBuiltIn"),
    refused("a refused answer in a block", answered(PARSE, "if (!parsed.success) { count(); throw new StoreError(); } return parsed.data;")),
    refused("a refused answer, compared", answered(PARSE, "if (parsed.success === false) throw new StoreError(); return parsed.data;")),
    refused("a refused answer in the else branch", answered(PARSE, "if (parsed.success) { return parsed.data; } else { throw new StoreError(); }")),
    refused("a refused answer behind an exit for success", answered(PARSE, "if (parsed.success) return parsed.data; throw new StoreError();")),
    refused("a refused answer under a finally", answered("", `try { ${PARSE} if (!parsed.success) throw new StoreError(); return parsed.data; } finally { count(); }`)),
    refused("a refused answer, asynchronously", answered("const parsed = await Reply.safeParseAsync(await response.json());")),
    refused("a refused answer for z.safeParse", `import * as z from "zod/mini"; ${answered("const parsed = z.safeParse(Reply, await response.json());")}`),
    refused("a refused answer with a fallback for broken JSON", answered("const parsed = Reply.safeParse(await response.json().catch(() => null));")),
    refused("a refused answer inside a condition", answered("", `if (ready) { const body = await response.json(); const parsed = Reply.safeParse(body); if (!parsed.success) throw new StoreError(); }`)),
    refused("a refused answer as an HTTPException", answered(PARSE, "if (!parsed.success) throw new HTTPException(502, { message: 'Unexpected reply' }); return parsed.data;"), "HTTPException"),
    refused("a refused answer under a finally that throws", answered(PARSE, "try { count(); } catch { retry(); } finally { if (!parsed.success) throw new StoreError(); }")),
    refused("a refused answer in a function inside a try", `function make() { try { return ${answered(PARSE)} } catch { return null; } }`),
    refused("a refused answer in a variable", answered("const body: unknown = await response.json(); const parsed = Reply.safeParse(body);")),
    refused("a refused answer behind two variables", answered("const body = await response.json(); const value = body; const parsed = Reply.safeParse(value);")),
    refused("a refused answer read in a try", answered("let body: unknown = null; try { body = await response.json(); } catch { body = undefined; } const parsed = Reply.safeParse(body);")),
    refused("a refused answer of a fetch in place", "async function read() { const parsed = Reply.safeParse(await (await fetch(url)).json()); if (!parsed.success) throw new StoreError(); return parsed.data; }"),
    refused("a refused answer of an own client", "async function read() { const answer = await client.get(url); const parsed = Reply.safeParse(await answer.json()); if (!parsed.success) throw new StoreError(); return parsed.data; }"),
    refused("a refused answer of a fetch in a try", "async function read() { let answer; try { answer = await fetch(url); } catch (error) { throw new StoreError('offline', { cause: error }); } const parsed = Reply.safeParse(await answer.json()); if (!parsed.success) throw new StoreError(); return parsed.data; }"),
    lost("a nested catch", caught("try { await undo(); } catch { throw new UndoError(); } throw error;"), "UndoError"),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-lost-error-cause"])).resolves.toBeGreaterThan(0);
});
