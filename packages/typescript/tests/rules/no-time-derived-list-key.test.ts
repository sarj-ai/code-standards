import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-time-derived-list-key.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const JSX = { parserOptions: { lang: "tsx" as const } };
const flagged = [{ messageId: "noTimeDerivedKey" }];
const FILE = "src/feed/row-list.tsx";

ruleTester({ lang: "tsx" }).run("no-time-derived-list-key", rule, {
  valid: [
    { name: "event id key", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.id} />);" },
    { name: "time with an id", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={`${m.timestamp}-${m.id}`} />);" },
    { name: "time with an event id name", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={`${m.eventId}-${m.timestamp}`} />);" },
    { name: "path segment that merely contains a live word", filename: "src/delivery/order-details/list.tsx", languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.timestamp} />);" },
    { name: "time with a sequence number", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.timestamp + m.sequence} />);" },
    { name: "time zone is not a time field", filename: FILE, languageOptions: JSX, code: "const a = zones.map((z) => <Option key={z.timeZone} />);" },
    { name: "file outside the live list paths", filename: "src/orders/order-list.tsx", languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.timestamp} />);" },
    { name: "map keyed by id", filename: FILE, code: "const seen = new Map(); function add(m) { seen.set(m.id, m); }" },
    { name: "set on a non-map", filename: FILE, code: "function add(headers, m) { headers.set(m.timestamp, 'x'); }" },
    { name: "test file", filename: "src/feed/rows.test.tsx", languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.timestamp} />);" },
    { name: "custom path patterns", filename: "src/feed/rows.tsx", languageOptions: JSX, options: [{ pathPatterns: ["src/other/**"] }], code: "const a = rows.map((m) => <Row key={m.timestamp} />);" },
  ],
  invalid: [
    { name: "timestamp key", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.timestamp} />);", errors: flagged },
    { name: "created_at key", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.created_at} />);", errors: flagged },
    { name: "camel case created at", filename: "src/feed/event-list.tsx", languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.createdAt} />);", errors: flagged },
    { name: "template of time fields", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={`${m.time}`} />);", errors: flagged },
    { name: "wrapped in a conversion", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={String(m.timestamp)} />);", errors: flagged },
    { name: "method on the time field", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.timestamp.toISOString()} />);", errors: flagged },
    { name: "plain time variable", filename: FILE, languageOptions: JSX, code: "function R({ timestamp }) { return <Row key={timestamp} />; }", errors: flagged },
    { name: "map keyed by timestamp", filename: FILE, code: "const byTime = new Map(); function add(m) { byTime.set(m.timestamp, m); }", errors: flagged },
    { name: "map held in a ref", filename: FILE, code: "function useRows() { const ref = useRef(new Map()); return (m) => ref.current.set(m.created_at, m); }", errors: flagged },
    { name: "time with an index", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m, index) => <Row key={`${m.created_at}:${index}`} />);", errors: flagged },
    { name: "timestamp on a loop variable", filename: FILE, languageOptions: JSX, code: "const a = rows.map((i) => <Row key={i.timestamp} />);", errors: flagged },
    { name: "timestamp on a named receiver", filename: FILE, languageOptions: JSX, code: "const a = rows.map((grid) => <Row key={grid.timestamp} />);", errors: flagged },
    { name: "Date.now key", filename: FILE, languageOptions: JSX, code: "const a = rows.map(() => <Row key={Date.now()} />);", errors: flagged },
    { name: "sentAt key", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.sentAt} />);", errors: flagged },
    { name: "startTime key", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.startTime} />);", errors: flagged },
    { name: "time with a non-identity field", filename: FILE, languageOptions: JSX, code: "const a = rows.map((m) => <Row key={`${m.valid}-${m.timestamp}`} />);", errors: flagged },
    { name: "typed Map parameter", filename: FILE, code: "function add(byTime: Map<number, Row>, m: Row) { byTime.set(m.timestamp, m); }", errors: flagged },
    { name: "stream directory", filename: "src/stream/list.tsx", languageOptions: JSX, code: "const a = rows.map((m) => <Row key={m.timestamp} />);", errors: flagged },
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-time-derived-list-key"])).resolves.toBeGreaterThan(0);
});
