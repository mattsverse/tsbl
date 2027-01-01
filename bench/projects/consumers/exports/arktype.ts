import { scope, type } from "arktype";

export const Text = type("string");
export const Count = type("number");
export const BooleanType = type("boolean");
export const Row = type({ id: "number", name: "string" });
export const Profile = type({ age: "number", "friends?": "string[]" });
export const Maybe = type("string | undefined");
export const List = type("string[]");
export const Email = type("string.email");
export const Branded = type("Date#Created");
export const Narrowed = type("number > 1");
export const Dict = type({ "[string]": "string" });
export const ListViaMethod = type("string").array();
export type RowOutput = typeof Row.infer;

export const People = scope({ user: { name: "string" } });
export const Member = People.type("user");
export const Roles = scope({
  user: Row,
  admin: ["user", "&", { role: "'admin'" }],
});
export const Aliases = scope({ name: "string", handle: "name" });

export const Account = type({
  name: "0 < string <= 32",
  email: Email,
  age: "number.integer >= 0",
  "role?": "'admin' | 'member'",
  tags: "string[] <= 3",
  plan: "'free' | 'pro' = 'free'",
});
export const Accounts = Account.array();
export const Admin = Account.and({ role: "'admin'" });
export const Settings = type({
  "label?": "string",
  hidden: "boolean",
  "hint?": "string | undefined",
  retries: "number",
});

export const Identity = Account.pick("email", "role");
export const Details = Account.omit("email", "plan");
export const Complete = Account.required();
export const Patch = Account.partial();
export const Owner = Account.get("name");
export const Staff = Account.merge({ role: "'admin'" });

export const Action = type({
  "+": "delete",
  kind: "'create'",
  account: Account,
}).or({
  kind: "'delete'",
  id: "string.uuid",
});

export const Content = type("(string <= 65536) | null");
export const Bounded = type("string <= 1000000 | number[] >= 10000");
export const label = (max: number) => type(`string <= ${max}`);

const even = (n: number) => n % 2 === 0;
export const Numbers = scope({
  even: ["number", ":", even],
  settings: { limit: "even = 4" },
});
export const EvenSettings = Numbers.type("settings");
export const SettingNames = Numbers.type("keyof settings");

declare const scalar: "string" | "number";
export const Scalar = type(scalar);

declare function inspect<I, O>(schema: { inferIn: I; infer: O }): {
  input: I;
  output: O;
};
export const AccountTypes = inspect(Account);
