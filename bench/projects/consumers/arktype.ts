import { type } from "arktype";

const params = type({
  name: "string",
  "tags?": "string[]",
  size: type("string").pipe(value => value.length),
});

type Input = typeof params.inferIn;
type Output = typeof params.infer;
const valid: Input = { name: "one", size: "lots" };
const parsed: Output = params.assert(valid);
const size: number = parsed.size;
const invalidInput: Input = { name: "two", size: 2 }; // TS2322
const invalidOutput: Output = { name: "two", size: "lots" }; // TS2322
const wrongTag: Input = { ...valid, tags: [123] }; // TS2322

const role = type("'owner' | 'guest'");
const owner: typeof role.infer = "owner";
const missing: typeof role.infer = "other"; // TS2322

const created = type("Date#Created").atOrAfter(new Date(0));
const when: typeof created.infer = created.assert(new Date());
const validDate: Date = when;
const milliseconds: number = when.getTime();
const unbranded: typeof created.infer = new Date(); // TS2322
const wrongTime: string = when.getTime(); // TS2322
const before = type("Date<d'2023-01-12'");
const date: Date = before.infer;
const text: string = before.infer; // TS2322
