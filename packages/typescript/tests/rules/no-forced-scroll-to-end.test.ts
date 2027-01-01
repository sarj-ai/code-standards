import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-forced-scroll-to-end.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const IMPORTS = `import * as React from "react";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { group, isNearEnd, Row, Rows, useChat } from "./chat";
`;
const SCROLL = "box.current?.scrollTo({ behavior: 'smooth', top: box.current.scrollHeight });";
const ROWS = "{messages.map((message) => <Row key={message.id} text={message.text} />)}";
const file = (code: string, filename = "/app/src/chat.tsx") => ({ code: IMPORTS + code, filename });
const view = (body: string, rows = ROWS) => `function Chat({ away, box, open }) {
  const chat = useChat();
  const { failure, messages, selected } = chat;
  const marker = useRef(null);
  const pinned = useRef(true);
  const [files, setFiles] = useState([]);
  const [query, setQuery] = useState("");
  ${body}
  return <div onScroll={() => { pinned.current = isNearEnd(box.current); }} ref={box}>${rows}</div>;
}`;
const effect = (body: string, dependency = "messages", rows?: string) => view(`useEffect(() => { ${body} }, [${dependency}]);`, rows);
const hook = (parameter: string, dependency: string, name = "useFollowEnd", condition = "box.current") => `function ${name}(${parameter}) { const box = useRef(null); useEffect(() => { if (${condition}) box.current.scrollTop = box.current.scrollHeight; }, [${dependency}]); return box; }`;
const rearmed = (count: string, condition = "count > seen.current", rest = "") => view(`const seen = useRef(0); const count = ${count}; useEffect(() => { ${rest} if (${condition}) pinned.current = true; seen.current = count; if (!pinned.current) return; ${SCROLL} }, [messages]);`);
const growthEffect = (body: string) => view(`const seen = useRef(0); useEffect(() => { ${body} seen.current = messages.length; }, [messages, open]);`);
const grow = "if (messages.length > seen.current) pinned.current = true;";
const accepted = (name: string, code: string, filename?: string) => ({ name, ...file(code, filename) });
const reported = (name: string, code: string, list = "messages") => ({ name, ...file(code), errors: [{ messageId: "askReader", data: { list } }] });
const reportsPin = (name: string, code: string, list = "messages") => ({ name, ...file(code), errors: [{ messageId: "keepPin", data: { list, pin: "pinned" } }] });

ruleTester({ lang: "tsx" }).run("no-forced-scroll-to-end", rule, {
  valid: [
    accepted("a pinned ref", effect(`if (!pinned.current) return; ${SCROLL}`)),
    accepted("a pinned ref around the scroll", effect(`if (pinned.current) { ${SCROLL} }`)),
    accepted("a pinned ref before &&", effect("pinned.current && box.current.scrollTo(0, box.current.scrollHeight);")),
    accepted("a pinned ref in a conditional", effect("pinned.current ? box.current.scrollTo(0, box.current.scrollHeight) : null;")),
    accepted("a pinned ref beside a check of the element", effect(`if (box.current === null || !pinned.current) return; ${SCROLL}`)),
    accepted("a pinned ref beside a check of the rows", effect(`if (messages.length === 0) return; try { if (!pinned.current) return; } finally { setQuery(""); } ${SCROLL}`)),
    accepted("a pinned ref in an earlier block", effect(`{ if (!pinned.current) return; } ${SCROLL}`)),
    accepted("a pinned ref in a try with an exiting catch", effect(`try { if (!pinned.current) return; } catch { return; } ${SCROLL}`)),
    accepted("a pinned ref in the surviving branch", effect(`if (open) { if (!pinned.current) return; } else { return; } ${SCROLL}`)),
    accepted("a visible marker chosen by filtering a DOM query", effect("const node = box.current; if (node === null) return; const visible = [...node.querySelectorAll('[data-end]')].find((el) => isNearEnd(el)); if (visible == null) return; node.scrollTop = node.scrollHeight;")),
    accepted("an exact count of visible markers", effect("const node = box.current; if (node === null) return; const visible = [...node.querySelectorAll('[data-end]')].filter((end) => isNearEnd(end)); if (visible.length === 0) return; node.scrollTop = node.scrollHeight;")),
    accepted("a truthiness check on the visible marker count", effect("const node = box.current; if (node === null) return; const visible = [...node.querySelectorAll('[data-end]')].filter((end) => isNearEnd(end)); if (!visible.length) return; node.scrollTop = node.scrollHeight;")),
    accepted("a loop that exits the effect if any pane is unpinned", effect(`for (const pane of chat.panes) { if (!pane.pinned) return; } ${SCROLL}`)),
    accepted("different position checks in both surviving arms", effect(`if (open) { if (!pinned.current) return; setQuery("open"); } else { if (away) return; setQuery("closed"); } ${SCROLL}`)),
    accepted("a pinned ref in a helper", effect("follow();").replace("useEffect(", `const follow = () => { if (pinned.current) { ${SCROLL} } }; useEffect(`)),
    accepted("a pinned ref in a named callback", view(`const follow = useCallback(() => { if (pinned.current) { ${SCROLL} } }, []); useEffect(follow, [follow, messages]);`)),
    accepted("a state that says the reader is away", effect(`if (!away) { ${SCROLL} }`, "away, messages")),
    accepted("the position read in the effect", effect(`const el = box.current; const gap = el.scrollHeight - el.scrollTop - el.clientHeight; if (gap > 80) return; ${SCROLL}`)),
    accepted("a helper that reads the position", effect(`if (!isNearEnd(box.current)) return; ${SCROLL}`)),
    accepted("only after a message of the user", effect(`if (messages.at(-1)?.role === "user") { ${SCROLL} }`)),
    accepted("another ref compared with null", effect(`if (marker.current === null) return; ${SCROLL}`)),
    accepted("only while the answer is pending", effect(`if (chat.pending) { ${SCROLL} }`)),
    accepted("a plan that a handler left in a ref", effect(`const plan = pinned.current; pinned.current = null; if (plan === "end") { ${SCROLL} }`)),
    accepted("the position of the window", effect("const gap = document.body.scrollHeight - window.scrollY; if (gap < 240) marker.current.scrollIntoView();", "messages", `${ROWS}<i ref={marker} />`)),
    accepted("a target that the position picks", effect("const el = box.current; el.scrollTo({ top: el.scrollTop > 80 ? el.scrollTop : el.scrollHeight });")),
    accepted("the larger of two other targets", effect("const el = box.current; el.scrollTo({ top: el.scrollHeight > el.clientHeight ? 0 : el.offsetTop });")),
    accepted("a pin that a message of the reader sets again", rearmed("messages.filter((message) => message.isOwn).length")),
    accepted("a pin that a helper's count sets again", rearmed("group(messages)")),
    accepted("a pin that the reader's sent count sets again", rearmed("chat.sent")),
    accepted("a pin that the count of a separate list sets again", rearmed("useMemo(() => messages.filter((message) => message.isOwn), [messages]).length")),
    accepted("a pin that a new row sets again when it is the reader's own", rearmed("messages.length", "count > seen.current && chat.isSent")),
    accepted("a pin that is set for every run", rearmed("messages.length", "box.current")),
    accepted("a positive growth reset restricted to one row", rearmed("messages.length", "count > seen.current && count === 1")),
    accepted("a positive growth reset restricted to one row with the count on the right", rearmed("messages.length", "count > seen.current && 1 === count")),
    accepted("a positive growth reset restricted to one row through an early return", rearmed("messages.length", "count > seen.current", "if (count > 1) return;")),
    accepted("a scroll restricted to the first row", effect(`if (messages.length === 1) { ${SCROLL} }`)),
    accepted("a pin that a new row clears", rearmed("messages.length").replace("pinned.current = true", "pinned.current = false")),
    accepted("a pin set only in the closed view before returning", view(`const seen = useRef(0); useEffect(() => { if (!open) { if (messages.length > seen.current) pinned.current = true; seen.current = messages.length; return; } if (pinned.current) { ${SCROLL} } }, [messages, open]);`)),
    accepted("a pin set only in the branch that does not scroll", view(`const seen = useRef(0); useEffect(() => { if (!open) { if (messages.length > seen.current) pinned.current = true; } else if (pinned.current) { ${SCROLL} } seen.current = messages.length; }, [messages, open]);`)),
    accepted("a write after the guard only affects later runs", view(`const seen = useRef(0); useEffect(() => { if (pinned.current) { ${SCROLL} } if (messages.length > seen.current) pinned.current = true; seen.current = messages.length; }, [messages]);`)),
    accepted("a write after a captured read only affects later runs", view(`const seen = useRef(0); useEffect(() => { const follow = pinned.current; if (messages.length > seen.current) pinned.current = true; seen.current = messages.length; if (follow) { ${SCROLL} } }, [messages]);`)),
    accepted("a conditional assignment that cannot set a false pin", rearmed("messages.length").replace("pinned.current = true", "pinned.current &&= true")),
    accepted("a nullish assignment that cannot set a false pin", rearmed("messages.length").replace("pinned.current = true", "pinned.current ??= true")),
    accepted("a pin set only when the list shrinks", rearmed("messages.length", "count < seen.current")),
    accepted("a pin set only when the count is unchanged", rearmed("messages.length", "count === seen.current")),
    accepted("a pin set only for the first row", rearmed("messages.length", "count > seen.current && seen.current === 0")),
    accepted("a pin set under a negated growth check", rearmed("messages.length", "!(count > seen.current)")),
    accepted("a pin set in the alternate of the growth check", growthEffect(`if (messages.length > seen.current) setQuery(""); else pinned.current = true; if (pinned.current) { ${SCROLL} }`)),
    accepted("a pin replaced by a position read before the guard", growthEffect(`${grow} pinned.current = isNearEnd(box.current); if (pinned.current) { ${SCROLL} }`)),
    accepted("a pin set only while closed with a separate open check", growthEffect(`if (!open && messages.length > seen.current) pinned.current = true; if (open && pinned.current) { ${SCROLL} }`)),
    accepted("a ref that blocks scrolling when set", growthEffect(`${grow} if (pinned.current) return; ${SCROLL}`)),
    accepted("an independent position check beside the pin", growthEffect(`${grow} if (pinned.current && isNearEnd(box.current)) { ${SCROLL} }`)),
    accepted("an independent position check in a separate return", growthEffect(`${grow} if (!isNearEnd(box.current)) return; if (!pinned.current) return; ${SCROLL}`)),
    accepted("a result-shaped guard that records position before testing it", view(`const seen = useRef(0); const shown = useRef(null); useEffect(() => {
      const key = isNearEnd(box.current) ? null : chat.id;
      shown.current = key;
      ${grow}
      seen.current = messages.length;
      if (!pinned.current || (key !== null && shown.current === key)) return;
      ${SCROLL}
    }, [messages]);`)),
    accepted("an independent position check in the same return", growthEffect(`${grow} if (!pinned.current || !isNearEnd(box.current)) return; ${SCROLL}`)),
    accepted("the length of a single-item tail", view(`const stage = messages.filter((message) => message.text).slice(-1); useEffect(() => { ${SCROLL} }, [stage.length]);`, "{stage.map((row) => <Row row={row} />)}")),
    accepted("a limit from elsewhere", effect(`if (messages.length > query) return; ${SCROLL}`)),
    accepted("a pin as the case of a switch", effect(`switch (true) { case pinned.current: ${SCROLL} }`)),
    accepted("a case beside a length", effect(`switch (messages.length) { case chat.sent: ${SCROLL} }`)),
    accepted("a switch that returns for an answer", effect(`switch (messages.at(-1)?.role) { case "assistant": return; } ${SCROLL}`)),
    accepted("an error while the reader is away", effect(`if (!pinned.current) throw new Error(); ${SCROLL}`)),
    accepted("the count of the reader's own messages", effect(SCROLL, "messages.filter((message) => message.isOwn).length")),
    accepted("the last of the reader's own messages", view(`const own = messages.filter((message) => message.isOwn); useEffect(() => { ${SCROLL} }, [own.at(-1)?.id]);`)),
    accepted("a view that has just opened", effect(`if (open && !chat.wasOpen) { ${SCROLL} }`)),
    accepted("a state whose name starts with open", effect(`if (chat.openAtEnd) { ${SCROLL} }`)),
    accepted("a sender with the number 0", effect(`if (messages.at(-1)?.sender === 0) { ${SCROLL} }`)),
    accepted("a hook that reads the length of a text", hook("value: string", "value", "useFollowEnd", "value.length > 0")),
    accepted("a hook that gets a text or nothing", hook("total: string | undefined", "total")),
    accepted("the first row", effect(SCROLL, "messages.at(0)?.id")),
    accepted("a pin that is set again for a fixed count", rearmed("messages.length", "messages.length > failure.current")),
    accepted("a pin that a state sets again", rearmed("messages.length", "chat.isSent")),
    accepted("a pin that is set again when the view opens", view(`useEffect(() => { pinned.current = true; }, [open]); useEffect(() => { if (!pinned.current) return; ${SCROLL} }, [messages]);`)),
    accepted("a pin that the effect clears", effect(`pinned.current = false; if (pinned.current) { ${SCROLL} }`)),
    accepted("a hook that follows a flag", hook("open: boolean", "open")),
    accepted("a hook that follows a step", `${hook("step: number", "step")} useFollowEnd(chat.step); useOther(chat.rows.length);`),
    accepted("a hook with a count in another place", `${hook("step: number, rows: number", "step")} useFollowEnd(chat.step, chat.rows.length);`),
    accepted("a hook that follows a key", hook("path: string", "path")),
    accepted("a hook that reads the length of another list", hook("chat: Chat, rows: Rows", "chat", "useFollowEnd", "rows.length > 0")),
    accepted("another ref that each row sets again", rearmed("messages.length").replace("pinned.current = true", "marker.current = true")),
    accepted("a guarded helper that starts itself again", effect("if (pinned.current) follow();").replace("useEffect(", `const follow = () => { ${SCROLL} requestAnimationFrame(follow); }; useEffect(`)),
    accepted("a function that isn't a hook", hook("count: number", "count", "Followed")),
    accepted("a number that a hook reads itself", hook("rows: number", "count", "useFollowEnd", "count > 0").replace("const box", "const count: number = useChat(); const box")),
    accepted("an effect that runs when the view opens", effect(SCROLL, "open")),
    accepted("an effect that runs once", effect(SCROLL, "")),
    accepted("a list that isn't shown", effect(SCROLL, "query", "{query}")),
    accepted("another part of the same object", effect(SCROLL, "chat.failure", "{chat.messages.map((message) => <Row text={message} />)}")),
    accepted("a value whose name starts like the list", effect(SCROLL, "chat.message", "{chat.messages.map((message) => <Row text={message} />)}")),
    accepted("the selected item of a list", effect(SCROLL, "messages.find((message) => message.isOpen)")),
    accepted("an item picked by a key", effect(SCROLL, "messages[selected]")),
    accepted("a helper that picks an item", effect(SCROLL, "group(messages, selected)")),
    accepted("a comparison of the list", effect(SCROLL, "messages.length > 0")),
    accepted("a string state for a child component", effect(SCROLL, "query", "<Rows query={query} />")),
    accepted("scrolling in the send handler", view(`const send = () => { ${SCROLL} }; useEffect(() => { document.title = "Chat"; }, [messages]);`)),
    accepted("scrolling in the cleanup", effect(`return () => { ${SCROLL} };`)),
    accepted("the top", effect("box.current.scrollTo({ top: 0 }); box.current.scrollTop = 0;")),
    accepted("the horizontal end", effect("box.current.scrollTo({ left: box.current.scrollHeight }); box.current.scrollTo(box.current.scrollHeight, 0); box.current.scrollLeft = box.current.scrollHeight;")),
    accepted("a page above the end", effect("box.current.scrollTop = box.current.scrollHeight - 400; box.current.scrollTop = 900 - box.current.clientHeight;")),
    accepted("a method that isn't a scroll", effect("box.current.resizeTo(0, box.current.scrollHeight);")),
    accepted("an element that doesn't come from a ref", effect("messages.panel.scrollTop = messages.panel.scrollHeight;")),
    accepted("the new item", effect("marker.current?.scrollIntoView();", "messages", "{messages.map((message) => <p ref={marker}>{message.text}</p>)}")),
    accepted("a filled element after the list", effect("marker.current?.scrollIntoView();", "messages", `${ROWS}<form ref={marker}><input /></form>`)),
    accepted("an empty element before the list", effect("marker.current?.scrollIntoView();", "messages", `<i ref={marker} />${ROWS}`)),
    accepted("an empty element of another prop", effect("marker.current?.scrollIntoView();", "messages", `${ROWS}<Row anchor={marker} />`)),
    accepted("an effect hook of another package", `import { useEffect as run } from "./hooks"; ${effect(SCROLL).replace("useEffect(", "run(")}`),
    accepted("a test", effect(SCROLL), "/app/src/chat.test.tsx"),
  ],
  invalid: [
    reported("scrollTo with an object", effect(SCROLL)),
    reported("scrollTo with two numbers", effect("box.current.scrollTo(0, box.current.scrollHeight);")),
    reported("scrollTop, after a check of the element", effect("const el = box.current; if (!el) return; el.scrollTop = el.scrollHeight;")),
    reported("the end without the visible height, in a constant", effect("const el = box.current; const end = el.scrollHeight - el.clientHeight; el.scrollTop = end;")),
    reported("useLayoutEffect of the namespace", view(`React.useLayoutEffect(() => { ${SCROLL} }, [messages]);`)),
    reported("an empty element after the list", effect("marker.current?.scrollIntoView({ block: 'end' });", "messages", `${ROWS}<div ref={marker}> </div>`)),
    reported("a frame and a timer", effect(`const toEnd = () => { ${SCROLL} }; requestAnimationFrame(() => { setTimeout(toEnd, 50); });`)),
    reported("a named callback", view(`const follow = useCallback(() => { ${SCROLL} }, []); useEffect(follow, [follow, messages]);`)),
    reported("a helper that one of two calls guards", effect("if (pinned.current) follow(); follow();").replace("useEffect(", `const follow = () => { ${SCROLL} }; useEffect(`)),
    reported("a guard of other work", effect(`if (pinned.current) setQuery(""); [1].forEach(() => { if (away) return; }); ${SCROLL}`)),
    reported("checks that don't ask about the reader", effect(`if (box.current === null || !messages.length || messages.at(-1) === undefined || messages.at(-1).id === "" || !open) return; ${SCROLL}`)),
    reported("the size of the content", effect("const el = box.current; const top = el.lastChild?.offsetTop ?? 0; const gap = 12; if (el.scrollHeight > el.clientHeight + 1) el.scrollTo({ top: el.scrollHeight - top > el.clientHeight - gap ? top : el.scrollHeight });")),
    reported("a check that the list has grown", view(`const seen = useRef(""); const key = \`n\${messages.length}\`; useEffect(() => { const grew = seen.current !== key; seen.current = key; if (!grew) return; ${SCROLL} }, [key]);`), "key"),
    { ...reported("a pin that each row sets again", rearmed("messages.length")), errors: [{ messageId: "keepPin", data: { list: "messages", pin: "pinned" } }] },
    { ...reported("a false pin set by logical assignment", rearmed("messages.length").replace("pinned.current = true", "pinned.current ||= true")), errors: [{ messageId: "keepPin", data: { list: "messages", pin: "pinned" } }] },
    { ...reported("a pin set before the guard in the open branch", view(`const seen = useRef(0); useEffect(() => { if (open) { if (messages.length > seen.current) pinned.current = true; seen.current = messages.length; if (pinned.current) { ${SCROLL} } } }, [messages, open]);`)), errors: [{ messageId: "keepPin", data: { list: "messages", pin: "pinned" } }] },
    { ...reported("a pin that each row of a cleaned list sets again", view(`const rows = useMemo(() => messages.filter((message) => message.text), [messages]); const items = useMemo(() => { const made = []; for (const row of rows) made.push(row); return made; }, [rows]); const seen = useRef(0); useEffect(() => { if (seen.current < rows.length) pinned.current = true; seen.current = rows.length; if (!pinned.current) return; ${SCROLL} }, [items]);`, "{items.map((row) => <Row row={row} />)}")), errors: [{ messageId: "keepPin", data: { list: "items", pin: "pinned" } }] },
    { ...reported("a pin that each shown row of a cleaned list sets again", view(`const rows = useMemo(() => messages.filter((message) => message.text), [messages]); const seen = useRef(0); useEffect(() => { if (rows.length > seen.current) pinned.current = true; seen.current = rows.length; if (!pinned.current) return; ${SCROLL} }, [rows]);`, "{rows.map((row) => <Row row={row} />)}")), errors: [{ messageId: "keepPin", data: { list: "rows", pin: "pinned" } }] },
    reported("a hook that gets a count", hook("count: number", "count", "useFollowEnd", "count > 0"), "count"),
    reported("a hook that the file calls with a length", `${hook("dep: number", "dep")} useFollowEnd(chat.rows.length);`, "dep"),
    reported("a hook that gets an array of texts", hook("rows: string[]", "rows"), "rows"),
    reported("a hook that gets a list", hook("rows: readonly string[]", "rows"), "rows"),
    reported("a hook in a constant that reads the length of a property", hook("chat: Chat", "chat", "", "chat.items.length > 0").replace("function (", "const useFollowEnd = function ("), "chat"),
    reported("a list of which a part is shown", effect(SCROLL, "messages", "{messages.filter((message) => message.text).map((message) => <Row message={message} />)}")),
    reported("the filtered list that is shown", view(`const rows = messages.filter((message) => message.text); useEffect(() => { ${SCROLL} }, [rows.length]);`, "{rows.map((row) => <Row row={row} />)}"), "rows.length"),
    reported("a view that is open", effect(`if (!chat.isOpen) return; ${SCROLL}`)),
    reported("a count in a constant", view(`const rows = messages.length; useEffect(() => { if (rows > 0) { ${SCROLL} } }, [rows]);`), "rows"),
    reported("a prior guard that only one arm tests", effect(`if (open) { if (!pinned.current) return; } else { setQuery("closed"); } ${SCROLL}`)),
    reported("a loop that stops iterating but still scrolls", effect(`for (const pane of chat.panes) { if (!pane.pinned) break; } ${SCROLL}`)),
    reported("a switch with only a default", effect(`switch (chat.mode) { default: ${SCROLL} }`)),
    reported("a scroll in an if test", effect("if (box.current.scrollTo(0, box.current.scrollHeight)) setQuery('end');")),
    reported("a scroll in a ternary test", effect("box.current.scrollTo(0, box.current.scrollHeight) ? setQuery('end') : setQuery('');")),
    reported("a scroll in a switch discriminant", effect("switch (box.current.scrollTo(0, box.current.scrollHeight)) { case undefined: setQuery('end'); }")),
    reported("a scroll in the first switch case test", effect("switch (chat.mode) { case box.current.scrollTo(0, box.current.scrollHeight): setQuery('end'); }")),
    reported("contents of the single streaming tail item", view(`const stage = messages.slice(-1); useEffect(() => { ${SCROLL} }, [stage.at(-1)?.text]);`, "{stage.map((row) => <Row row={row} />)}"), "stage.at(-1)?.text"),
    reported("a tail that can be extended after slicing", view(`const stage = messages.slice(-1); stage.push(chat.next); useEffect(() => { ${SCROLL} }, [stage.length]);`, "{stage.map((row) => <Row row={row} />)}"), "stage.length"),
    reported("the length of a tail with two rows", view(`const stage = messages.slice(-2); useEffect(() => { ${SCROLL} }, [stage.length]);`, "{stage.map((row) => <Row row={row} />)}"), "stage.length"),
    reportsPin("a position-derived write in the opposite branch", growthEffect(`${grow} else pinned.current = isNearEnd(box.current); if (pinned.current) { ${SCROLL} }`)),
    reportsPin("a later logical assignment that preserves a true pin", growthEffect(`${grow} pinned.current &&= true; if (pinned.current) { ${SCROLL} }`)),
    reportsPin("a positive comparison with the held count on the left", rearmed("messages.length", "seen.current < count")),
    reportsPin("a pin set before a recorded result and an alternate target", view(`const seen = useRef(0); const shown = useRef(null); const ended = chat.ended; useEffect(() => {
      const node = box.current;
      if (node === null) return;
      ${grow}
      seen.current = messages.length;
      if (!pinned.current || (ended !== null && shown.current === ended)) return;
      requestAnimationFrame(() => {
        const proof = ended === null ? undefined : [...node.querySelectorAll("[data-proof]")].at(-1)?.closest("[data-card]");
        if (proof == null) node.scrollTop = node.scrollHeight;
        else { node.scrollTop += proof.getBoundingClientRect().top; shown.current = ended; }
      });
    }, [messages, ended]);`)),
    reported("a switch that asks nothing before", effect(`switch (chat.mode) { case "a": setQuery("a"); } ${SCROLL}`)),
    reported("the length", effect(SCROLL, "query, messages.length"), "messages.length"),
    reported("a text of the last item", view(`const last = messages[messages.length - 1]; const text = last?.text ?? ""; useEffect(() => { ${SCROLL} }, [text]);`), "text"),
    reported("a marker made from the list", effect(SCROLL, "`${messages.length}`"), "`${messages.length}`"),
    reported("a list that a helper and a filter make", view(`const rows = messages.filter(Boolean); useEffect(() => { ${SCROLL} }, [messages]);`, "{group(rows).map((row) => <Row row={row} />)}")),
    reported("one of two lists", view(`const shown = open ? messages : files; useEffect(() => { ${SCROLL} }, [messages]);`, "{shown.map((row) => row)}")),
    reported("the object that holds the list", effect(SCROLL, "chat", "{chat.messages.map((message) => <Row text={message} />)}"), "chat"),
    reported("an array state for a child component", effect(SCROLL, "files", "<Rows files={files} />"), "files"),
  ],
});

it("executes the documented examples", async () => {
  await expect(verifyRuleExamples(RULES["no-forced-scroll-to-end"])).resolves.toBeGreaterThan(0);
});
