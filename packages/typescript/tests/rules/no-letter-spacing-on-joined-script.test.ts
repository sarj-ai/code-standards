import { expect, it } from "vitest";

import { RULES } from "../../src/catalog.js";
import rule from "../../src/rules/no-letter-spacing-on-joined-script.js";
import { verifyRuleExamples } from "../../src/verify-rule-examples.js";
import { ruleTester } from "./_tester.js";

const ERRORS = [{ messageId: "spacedArabic" }];

function view(jsx: string, code = ""): string {
  return `const unrelated = "مكالمة"; ${code} export function View({ isAr, lang, active, text, rows, t }) { return ${jsx}; }`;
}

function classed(tokens: string): string {
  return view(`<p className="${tokens}">مكالمة</p>`);
}

function chosen(expression: string, text = "{isAr ? \"مكالمة\" : \"Call\"}"): string {
  return view(`<p className={${expression}}>${text}</p>`);
}

function separately(name: string, codes: readonly string[]) {
  return codes.map((code, index) => ({ name: `${name} (${index + 1})`, code }));
}

function reported(name: string, codes: readonly string[]) {
  return separately(name, codes).map((test) => ({ ...test, errors: ERRORS }));
}

ruleTester({ lang: "tsx" }).run("no-letter-spacing-on-joined-script", rule, {
  valid: [
    ...separately("no positive spacing", ["text-xs", "tracking-normal", "tracking-tight", "-tracking-[1px]", "tracking-[0]", "tracking-[0em]", "tracking-[0.0px]", "tracking-[-0.02em]", "tracking-[normal]", "tracking-[var(--label)]", "tracking-label", "[letter-spacing:0]"].map(classed)),
    ...separately("not for Arabic or not for the own text", ["ltr:tracking-wider", "sm:ltr:tracking-wider", "before:tracking-wide", "placeholder:tracking-wide", "[&_th]:tracking-wide"].map(classed)),
    ...separately("a reset beside it", ["tracking-wider rtl:tracking-normal", "sm:tracking-wider rtl:tracking-[0]", "tracking-wider tracking-normal"].map(classed)),
    ...separately("chosen by the language", [
      chosen("lang === \"en\" && \"tracking-wider\""), chosen("isAr ? \"\" : \"tracking-wide\""), chosen("`text-xs ${isAr ? \"\" : \"tracking-wide\"}`"), chosen("cn(\"text-xs\", !isAr && \"tracking-wide\")"), chosen("cn({ \"tracking-wide\": !isAr })"),
      chosen("cn(\"tracking-wide\", isAr && \"tracking-normal\")"),
      "export function View({ lang }) { const caps = lang === \"en\"; return <p className={caps ? \"tracking-wide\" : \"\"}>{caps ? \"Call\" : \"مكالمة\"}</p>; }",
    ]),
    ...separately("spacing and text in opposite branches", [
      chosen("active ? \"tracking-wide\" : \"\"", "{active ? \"ON\" : \"متوقف\"}"), chosen("text !== null && \"tracking-wide\"", "{text === null ? \"متوقف\" : text}"),
      view("<div>{active ? null : <p className={active ? \"tracking-wide\" : \"\"}>متوقف</p>}</div>"),
    ]),
    ...separately("no joined letters", ["Call", "١٢٣", "م", "دار", "ا ب ت", "{text}", "أو", "{t(\"مكالمة\")}", "{text === \"مكالمة\" ? \"ON\" : \"OFF\"}", "{text.replace(\"مكالمة\", \"Call\")}", "{rows.map((row) => row.name)}"].map((text) => view(`<p className="tracking-wide">${text}</p>`))),
    ...separately("the descendant does not take it", [
      view("<div className=\"tracking-wide\">Call <p className=\"tracking-normal\">مكالمة</p></div>"), view("<div className=\"tracking-wide\"><p style={{ letterSpacing: 0 }}>مكالمة</p></div>"),
      view("<div className=\"tracking-wide\"><Card>مكالمة</Card></div>"), view("<div className=\"tracking-wide\"><span className=\"sr-only\">مكالمة</span></div>"), view("<select className=\"tracking-wide\"><option>مكالمة</option></select>"),
    ]),
    ...separately("inline style", ["0", "\"0\"", "\"-0.02em\"", "\"normal\"", "isAr ? 0 : \"0.1em\"", "text"].map((value) => view(`<p style={{ letterSpacing: ${value} }}>مكالمة</p>`))),
    { name: "an inline reset wins over the class", code: view("<p className=\"tracking-wide\" style={{ letterSpacing: 0 }}>مكالمة</p>") },
    { name: "an attribute is not text", code: view("<p className=\"tracking-wide\" title=\"مكالمة\">Call</p>") },
    { name: "a test file", filename: "src/view.test.tsx", code: classed("tracking-wide") },
    ...separately("local component near misses", [
      "const Head = ({ eyebrow, title }) => <header><p className=\"tracking-wide\">{eyebrow}</p><h2>{title}</h2></header>; export const View = () => <Head eyebrow=\"Call\" title=\"أثناء المكالمة\" />;",
      "export function GroupLabel({ children }) { return <div className=\"tracking-wide\">{children}</div>; } const note = \"مكالمة\";",
      "function GroupLabel({ children, className }) { return <div className={cn(\"tracking-wide\", className)}>{children}</div>; } export const View = () => <GroupLabel className=\"rtl:tracking-normal\">مساحة العمل</GroupLabel>;",
      "function Head({ eyebrow, isAr }) { if (isAr) return <p>{eyebrow}</p>; return <p className=\"tracking-wide\">{eyebrow}</p>; } export const View = () => <Head isAr eyebrow=\"أثناء المكالمة\" />;",
      "function Head({ eyebrow, spaced }) { return <p className={spaced ? \"tracking-wide\" : \"\"}>{eyebrow}</p>; } export const View = () => <Head spaced={false} eyebrow=\"أثناء المكالمة\" />;",
      "function Loop({ text }) { return <div><p className=\"tracking-wide\">{text}</p><Loop text={text} /></div>; } const unrelated = \"مكالمة\";",
    ]),
    ...separately("const array and record near misses", [
      "const NAV = [{ id: \"start\", title: \"ابدأ من هنا\" }]; export const Side = () => <nav>{NAV.map((section) => <p className=\"tracking-wide\" key={section.id}>{section.id}</p>)}</nav>;",
      "const GROUPS = [{ ar: \"الجهة المضيفة\", en: \"Host\" }] as const; export const View = ({ lang }) => <div>{GROUPS.map((group) => <p className=\"ltr:tracking-wide\">{lang === \"ar\" ? group.ar : group.en}</p>)}</div>;",
      "const LABEL = { employee: \"مشترك\", guest: \"Guest\" } as const; export const View = ({ kind }) => <span className=\"tracking-wide\">{LABEL[kind]}</span>;",
      "const LABEL = { employee: \"مشترك\", guest: \"Guest\" } as const; export const View = () => <span className=\"tracking-wide\">{LABEL[\"guest\"]}</span>;",
      "const SORT = { asc: \"تصاعدي\", desc: \"DESC\" } as const; export const View = ({ sortDir }) => <span className=\"tracking-wide\">{SORT[sortDir]}</span>;",
      "const NAV = [{ title: \"ابدأ من هنا\", lang: \"ar\" }, { title: \"Start\", lang: \"en\" }]; export const Side = () => <nav>{NAV.filter((s) => s.lang === \"en\").map((s) => <p className=\"tracking-wide\">{s.title}</p>)}</nav>;",
      "const BADGES = [{ label: \"مكالمة\", isCode: false }, { label: \"REQ-204\", isCode: true }] as const; export const List = () => <div>{BADGES.map((badge) => <span className={badge.isCode ? \"tracking-widest\" : \"\"}>{badge.label}</span>)}</div>;",
    ]),
    ...separately("round-2 false alarm protections", [
      "const COPY = { ar: \"مكالمة\", en: \"Call\" } as const; export function View({ isAr, lang }) { if (isAr) return <p>{COPY[lang]}</p>; return <p className=\"tracking-wider\">{COPY[lang]}</p>; }",
      "const COPY = { ar: \"مكالمة\", en: \"Call\" } as const; export const View = ({ lang }) => lang === \"en\" ? <p className=\"tracking-wider\">{COPY[lang]}</p> : <p>{COPY[lang]}</p>;",
      view("<p className=\"md:tracking-wider md:tracking-normal\">مكالمة</p>"),
      "function Head({ eyebrow, eyebrowClassName }) { const cls = cn(\"tracking-wide\", eyebrowClassName); return <p className={cls}>{eyebrow}</p>; } export const View = () => <Head eyebrow=\"أثناء المكالمة\" eyebrowClassName=\"tracking-normal\" />;",
      "function Inner({ text, spaced }) { return <p className={spaced ? \"tracking-wide\" : \"\"}>{text}</p>; } function Outer({ label, plain }) { return <Inner spaced={!plain} text={label} />; } export const View = () => <Outer plain={true} label=\"مكالمة\" />;",
      "export const View = ({ countByStatus, rows }) => <b className=\"tracking-wide\">{countByStatus(rows, \"مغلق\", \"short\")}</b>;",
      "export const View = ({ code, ready }) => <p className={code && ready ? \"tracking-wide\" : \"\"}>{code === null ? \"غير متوفر\" : code}</p>;",
      "export const View = ({ kind }) => <p className={kind === \"code\" ? \"tracking-wide\" : \"\"}>{kind === \"label\" ? \"مكالمة\" : \"REQ\"}</p>;",
      view("<div className=\"tracking-wide\"><span hidden>مكالمة</span></div>"),
    ]),
    ...separately("round-3 polish false alarm protections", [
      "const GROUPS = [{ ar: \"الجهة المضيفة\", en: \"Host\" }] as const; export function View({ isAr, lang }) { if (isAr) return null; return <div>{GROUPS.map((g) => <p className=\"tracking-wider\">{lang === \"ar\" ? g.ar : g.en}</p>)}</div>; }",
      "function Styled({ text, style }) { return <p style={{ letterSpacing: \"0.1em\", ...style }}>{text}</p>; } export const View = () => <Styled style={{ letterSpacing: 0 }} text=\"مكالمة\" />;",
      "export const View = ({ a, b }) => <p className={a && b ? \"tracking-wide\" : \"\"}>{!(a && b) ? \"مكالمة\" : \"Call\"}</p>;",
      "export const View = ({ code }) => <p className={code != null ? \"tracking-wide\" : \"\"}>{code ?? \"غير متوفر\"}</p>;",
      "export const View = ({ pick, getLabel, rows }) => <b className=\"tracking-wide\">{pick(rows, \"مغلق\")}{getLabel(rows, \"مغلق\", \"short\")}</b>;",
      view("<option className=\"tracking-wide\">مكالمة</option>"),
      view("<span hidden className=\"tracking-wide\">مكالمة</span>"),
      view("<span className=\"sr-only tracking-wide\">مكالمة</span>"),
      view("<div className=\"tracking-wide\"><p className={isAr ? \"tracking-normal\" : \"\"}>{isAr ? \"مكالمة\" : \"Call\"}</p></div>"),
      view("<p className='tracking-wide [[dir=\"rtl\"]_&]:tracking-normal'>مكالمة</p>"),
      view("<p className='tracking-wide [&[dir=\"rtl\"]]:tracking-normal'>مكالمة</p>"),
      view("<p className=\"tracking-wide [&:dir(rtl)]:tracking-normal\">مكالمة</p>"),
      view("<p className=\"tracking-wide [&:lang(ar)]:tracking-normal\">مكالمة</p>"),
      view("<p className=\"tracking-wide rtl:[letter-spacing:initial]\">مكالمة</p>"),
      "export const View = ({ isRTLMode }) => <p className={isRTLMode ? \"\" : \"tracking-wide\"}>مكالمة</p>;",
      "const ITEMS = [{ text: { label: \"مكالمة\" }, isCode: false, isKey: false }, { text: { label: \"ID\" }, isCode: true, isKey: false }] as const; export const View = () => <div>{ITEMS.map((item) => <span className={item.isCode || item.isKey ? \"tracking-widest\" : \"\"}>{item.text.label}</span>)}</div>;",
      "function Head({ eyebrow, labelClass }) { return <p className={cn(\"tracking-wide\", labelClass)}>{eyebrow}</p>; } export const View = () => <Head eyebrow=\"أثناء المكالمة\" labelClass=\"tracking-normal\" />;",
      "function Head({ eyebrow, spaced }) { return <p className={spaced ? \"tracking-wide\" : \"\"}>{eyebrow}</p>; } export function View({ active }) { if (!active) return <Head spaced={active} eyebrow=\"مكالمة\" />; return <Head spaced={active} eyebrow=\"Call\" />; }",
      "const AR_LABEL = \"مكالمة\"; function Badge({ text, spaced }) { return <span className={spaced ? \"tracking-wide\" : \"\"}>{text}</span>; } export const View = ({ active }) => <Badge spaced={active} text={active ? \"ON\" : AR_LABEL} />;",
      "const COPY = { ar: \"مكالمة\", en: \"Call\" } as const; export function View({ lang }) { switch (lang) { case \"en\": return <p className=\"tracking-wide\">{COPY[lang]}</p>; default: return <p>{COPY[lang]}</p>; } }",
    ]),
  ],
  invalid: [
    { name: "spaced Arabic heading", code: classed("tracking-wider"), errors: ERRORS },
    ...reported("positive spacing", ["tracking-wide", "tracking-widest", "tracking-[0.2em]", "tracking-[.02em]", "tracking-[1px]", "sm:tracking-wider", "rtl:tracking-wide", "!tracking-wide", "[letter-spacing:0.1em]", "sm:tracking-normal tracking-wide", "tracking-normal sm:tracking-wide", "tracking-normal tracking-wide", "tracking-wide tracking-noop", "tracking-wide hover:rtl:tracking-normal", "tracking-wide -tracking-tight", "tracking-wide -tracking-tighter", "tracking-wide -tracking-[-0.02em]"].map(classed)),
    ...reported("text in the file", ["{isAr ? \"مكالمة\" : \"Call\"}", "{active && \"مكالمة\"}", "{text || \"مكالمة\"}", "{`مكالمة ${text}`}", "{\"مكالمة \" + text}", "{unrelated}", "{t(\"مكالمة\", \"Call\")}", "{t(lang, `مكالمة ${text}`, `Call ${text}`)}", "گپ", "پیگیری", "مُدَّة", "<><b>مكالمة</b></>", "{active ? <b>مكالمة</b> : null}"].map((text) => view(`<p className="tracking-wide">${text}</p>`))),
    ...reported("passed down", [
      view("<div className=\"tracking-wide\"><div><span className=\"font-bold\">مكالمة</span></div></div>"), view("<div className=\"tracking-wide\"><motion.span>مكالمة</motion.span></div>"), view("<div className=\"tracking-wide\"><p className=\"ltr:tracking-wider\">مكالمة</p></div>"),
      view("<div className=\"tracking-wide\"><p className=\"tracking-wider\">مكالمة</p></div>"), view("<div className=\"tracking-wide\"><p className=\"placeholder:tracking-normal\">مكالمة</p></div>"), view("<div className=\"tracking-wide\"><p className=\"sm:tracking-normal\">مكالمة</p></div>"),
      view("<div className=\"tracking-wide\"><span aria-hidden=\"true\">مكالمة</span></div>"),
    ]),
    ...reported("other ways to set it", [
      chosen("cn(\"text-xs\", active && \"tracking-wide\")"), chosen("active ? \"tracking-wide\" : \"tracking-normal\""), chosen("active ? \"tracking-wide\" : \"tracking-wider\""), chosen("text === null && \"tracking-wide\"", "{text !== null ? text : \"متوقف\"}"), chosen("`tracking-wide ${text}`"), view("<p className={LABEL}>مكالمة</p>", "const LABEL = \"text-xs tracking-wide\";"),
      view("<Badge className=\"tracking-wide\">مكالمة</Badge>"), view("<p style={{ letterSpacing: \"0.1em\" }}>مكالمة</p>"), view("<p className=\"tracking-normal\" style={{ letterSpacing: 1 }}>مكالمة</p>"),
      view("<p className=\"tracking-wide\" style={{ letterSpacing: undefined }}>مكالمة</p>"), view("<p style={{ letterSpacing: GAP }}>مكالمة</p>", "const GAP = \"0.1em\";"),
      "export const View = ({ sortDirection }) => <p className={sortDirection ? \"tracking-wider\" : \"tracking-wide\"}>مكالمة</p>;",
      "export function View({ isAr }) { if (isAr) return <p className=\"tracking-wider\">مكالمة</p>; return <p>Call</p>; }",
      "export const View = ({ isCompact }) => <p className={cn(\"tracking-wider\", isCompact && \"tracking-normal\")}>مكالمة</p>;",
      "export const View = ({ active }) => <p className={`tracking-normal ${active && \"tracking-wider\"}`}>مكالمة</p>;",
      view("<span aria-hidden=\"true\" className=\"tracking-wide\">مكالمة</span>"),
    ]),
    ...reported("local component props and children", [
      "const SectionHead = ({ eyebrow, title }) => <header><p className=\"tracking-wide\">{eyebrow}</p><h2>{title}</h2></header>; export const Overview = () => <SectionHead eyebrow=\"أثناء المكالمة\" title=\"خطوات ثابتة\" />;",
      "function SectionHead(props) { return <p className=\"tracking-wide\">{props.eyebrow}</p>; } export const Overview = () => <SectionHead eyebrow=\"أثناء المكالمة\" />;",
      "function GroupLabel({ children }) { return <div className=\"px-3 text-xs tracking-wide\">{children}</div>; } export const Menu = () => <nav><GroupLabel>مساحة العمل</GroupLabel></nav>;",
      "const Label = ({ labelAr, labelEn, t }) => <p className=\"tracking-wide\">{t(labelAr, labelEn)}</p>; export const View = ({ t }) => <Label t={t} labelAr=\"مكالمة\" labelEn=\"Call\" />;",
    ]),
    ...reported("const arrays and label records", [
      "const NAV = [{ id: \"start\", title: \"ابدأ من هنا\" }, { id: \"agent\", title: \"الوكيل\" }]; export const Side = () => <nav>{NAV.map((section) => <p className=\"tracking-wide\" key={section.id}>{section.title}</p>)}</nav>;",
      "const GROUPS = [{ ar: \"الجهة المضيفة\", en: \"Host\", key: \"host\" }] as const; export const Groups = ({ lang }) => <div>{GROUPS.map((group) => <p className=\"tracking-wide\" key={group.key}>{lang === \"ar\" ? group.ar : group.en}</p>)}</div>;",
      "const LABEL: Readonly<Record<\"employee\" | \"retiree\", string>> = { employee: \"مشترك\", retiree: \"متقاعد\" }; export const Persona = ({ kind }) => <span className=\"tracking-wide\">{LABEL[kind]}</span>;",
      "const COPY = { ar: \"مشترك\", en: \"Member\" } as const; export const Persona = ({ lang }) => <span className=\"tracking-wide\">{COPY[lang]}</span>;",
      "const COPY = { ar: \"مشترك\", en: \"Member\" } as const; export const Persona = () => <span className=\"tracking-wide\">{COPY[\"ar\"]}</span>;",
      "const CATEGORY_META = { it: { ar: \"تقنية المعلومات\", en: \"IT\" }, hr: { ar: \"الموارد البشرية\", en: \"HR\" } } as const; export const Ticket = ({ tk, t }) => { const meta = CATEGORY_META[tk.category] ?? CATEGORY_META.it; return <span className=\"tracking-wide\">{t(meta.ar, meta.en)}</span>; };",
      "const HEADERS = [\"المستند\", \"الحالة\"]; export const Table = () => <table><thead className=\"tracking-wider\"><tr>{HEADERS.map((h) => <th key={h}>{h}</th>)}</tr></thead></table>;",
      "export const View = () => { const content = useMemo(() => <span>مكالمة</span>, []); return <div className=\"tracking-wide\">{content}</div>; };",
    ]),
  ],
});

it("executes the public examples", async () => {
  await expect(verifyRuleExamples(RULES["no-letter-spacing-on-joined-script"])).resolves.toBe(2);
});
