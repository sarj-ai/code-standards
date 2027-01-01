/** @fileoverview no-forced-scroll-to-end — the documentation and executable examples of `@sarj/no-forced-scroll-to-end`. */
import type { RuleDocumentation } from "../documentation.js";

export const NO_FORCED_SCROLL_TO_END_DOCUMENTATION = {
  defaultLevel: "warning",
  summary: "Let the reader scroll up while an effect follows a growing list.",
  rationale:
    "An effect that scrolls to the end each time a chat, a transcript or a log grows also does so while somebody reads an earlier line. During a stream or a live call that happens every second, so the reader is pulled back down and can't read what came before.",
  remediation:
    "Follow the end only while the reader is there. Keep a ref called `pinned`, and return early from the effect while it is false. In `onScroll`, set it to true when fewer than 80 px are left below, and to false only when `scrollTop` went down: a smooth scroll of your own also starts far from the end, and a plain distance check would then unpin it. Set it to true when the reader sends a message, so they see it and the answer. Don't set it to true in the effect because a row was added: that pulls everybody down again. An empty element after the list that an `IntersectionObserver` watches works too. So does a box with `flex-col-reverse`, if one wrapper inside it holds all rows; without the wrapper the rows are shown in reverse.",
  category: "correctness",
  limitations: [
    "A dependency counts when it is a list that this component renders with `.map`, or is made from one: its length, its last item or a text of that item. A filtered copy counts only when the filtered rows are the ones shown, because it may hold only the reader's own messages. A `useState([])` list that goes to a child component counts too. A list that reaches a child in another way, that a `useMemo` builds from the dependency, or that is picked by a key such as `messages[channel]`, isn't found.",
    "In a function named like a hook, a parameter counts, unless it is typed as a string, when it is typed as an array, when the hook reads its `length`, when its name says count, length, size or total, or when a call in the same file passes a `length`. A key made from the list and passed as a string isn't found.",
    "The end must be visible in this file: `scrollTop = scrollHeight`, `scrollTo` or `scroll` with `scrollHeight`, or `scrollIntoView` on an empty element after the list, whatever its `block` is. The element must come from a ref. Scrolling the window isn't found.",
    "Functions of the component, timers and animation frames are followed. A function from another file, an observer or an event listener isn't. Neither is a send handler that scrolls again after the answer has arrived.",
    "A condition on the way to the scroll keeps the rule silent unless it is known to say nothing about the reader: whether the element exists, whether the list has rows or has grown, whether `open` or `isOpen` is true, or how large the content is. The rule doesn't prove that another condition asks for the reader's position.",
    "A pin that a positive growth comparison sets to true is reported when that write can reach the guard in the same callback. A separate position check or a later write from the reader's position can protect the scroll. A write after the guard can make a later invocation scroll, which this analysis does not follow. A count taken from a list of only the reader's own messages can legitimately rearm the pin.",
    "The length of a `slice(-1)` tail cannot increase as more rows arrive once the tail has one item. Depending on the text of that item can still trigger scrolling as it streams.",
    "The rule can report a finished log loaded once, a form whose rows are all added by the reader, or a box the reader cannot scroll. It does not test how the list is updated or whether the element is scrollable.",
    "A chat that adds only whole messages is reported like one that streams, because an answer can also arrive while the reader is further up.",
  ],
  examples: [
    {
      id: "forced-scroll",
      title: "Each new message pulls the reader down",
      scenarioId: "chat",
      outcome: "match",
      files: [
        {
          path: "src/chat.tsx",
          source: `"use client";
import { useEffect, useRef } from "react";

import { useMessages } from "./use-messages";

export function Chat() {
  const messages = useMessages();
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    box.current?.scrollTo({ behavior: "smooth", top: box.current.scrollHeight });
  }, [messages]);
  return (
    <div className="overflow-y-auto" ref={box}>
      {messages.map((message) => <p key={message.id}>{message.text}</p>)}
    </div>
  );
}
`,
        },
      ],
      focusPath: "src/chat.tsx",
      expectedCount: 1,
      public: true,
    },
    {
      id: "pinned-scroll",
      title: "The chat follows only while the reader is at the end, and again after they send",
      scenarioId: "chat",
      outcome: "no-match",
      files: [
        {
          path: "src/chat.tsx",
          source: `"use client";
import { useEffect, useRef } from "react";

import { sendMessage, useMessages } from "./use-messages";

export function Chat() {
  const messages = useMessages();
  const box = useRef<HTMLDivElement>(null);
  const pinned = useRef(true);
  const lastTop = useRef(0);
  useEffect(() => {
    if (pinned.current) box.current?.scrollTo({ behavior: "smooth", top: box.current.scrollHeight });
  }, [messages]);
  return (
    <>
      <div
        className="overflow-y-auto"
        onScroll={({ currentTarget: el }) => {
          if (el.scrollHeight - el.scrollTop - el.clientHeight < 80) pinned.current = true;
          else if (el.scrollTop < lastTop.current) pinned.current = false;
          lastTop.current = el.scrollTop;
        }}
        ref={box}
      >
        {messages.map((message) => <p key={message.id}>{message.text}</p>)}
      </div>
      <button
        onClick={() => {
          pinned.current = true;
          sendMessage("Hello");
        }}
        type="button"
      >
        Send
      </button>
    </>
  );
}
`,
        },
      ],
      focusPath: "src/chat.tsx",
      expectedCount: 0,
      public: true,
    },
  ],
} as const satisfies RuleDocumentation;
