import { z } from "zod";

export const VIEWS = ["overview", "agent", "claims"] as const;
export type Listed = (typeof VIEWS)[number];
export const LOOSE = ["overview", "agent", "claims"];
export type Loose = (typeof LOOSE)[number];

export const ViewSchema = z.enum(["overview", "agent", "claims"]);
export type Inferred = z.infer<typeof ViewSchema>;
export type Output = z.output<typeof ViewSchema>;
export type Parsed = z.TypeOf<typeof ViewSchema>;
const ListedSchema = z.enum(VIEWS);
export type ListedInferred = z.infer<typeof ListedSchema>;
export const DefaultSchema = z.enum(["overview", "agent", "claims"]).default("agent");
export type Defaulted = z.infer<typeof DefaultSchema>;
export const LiteralSchema = z.literal(["overview", "agent", "claims"]);
export type Literal = z.infer<typeof LiteralSchema>;
