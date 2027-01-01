interface Codec<T> { readonly parse: (value: unknown) => T }
export type TypeOf<C> = C extends Codec<infer T> ? T : never;
declare const makeCodec: <const T extends readonly string[]>(values: T) => Codec<T[number]>;
export const codec = { enum: makeCodec };
export const ViewCodec = codec.enum(["overview", "agent", "claims"]);
export type Decoded = TypeOf<typeof ViewCodec>;
