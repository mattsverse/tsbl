import * as v from "valibot";

export const Text = v.string();
export const Count = v.number();
export const Row = v.object({ id: v.number(), name: v.string() });
export const Rows = v.array(Row);
export const Union = v.union([v.number(), v.string()]);
export const Maybe = v.optional(v.string());
export const Length = v.pipe(v.string(), v.transform((s) => s.length));
export const Email = v.pipe(v.string(), v.email());
