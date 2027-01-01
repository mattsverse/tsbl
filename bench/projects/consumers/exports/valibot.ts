import * as v from "valibot";

export const Text = v.string();
export const Count = v.number();
export const Row = v.object({ id: v.number(), name: v.string() });
export const Rows = v.array(Row);
export const Union = v.union([v.number(), v.string()]);
export const Maybe = v.optional(v.string());
export const Length = v.pipe(v.string(), v.transform((s) => s.length));
export const Email = v.pipe(v.string(), v.email());

const Id = v.pipe(v.string(), v.uuid());
const Category = v.object({ id: Id, name: Text, parent: v.optional(Id) });
const Product = v.object({
  category: Category,
  image: v.optional(v.pipe(v.string(), v.url())),
});
const Item = v.object({ product: Product, quantity: Count });
export const Items = v.pipe(v.array(Item), v.minLength(1));
export const decode = (value: unknown) => v.parse(Item, value);
export const safe = (value: unknown) => v.safeParse(Item, value);
