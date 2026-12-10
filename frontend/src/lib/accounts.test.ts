import { describe, expect, it } from "vitest";
import { accountProblem } from "@/components/AddAccount";

describe("accountProblem", () => {
  const ok = { full_name: "Asha Rao", email: "asha@1xl.ae", password: "harbour-lights-7" };

  it("accepts a complete account", () => {
    expect(accountProblem(ok, 1, true)).toBeNull();
    expect(accountProblem(ok, null, false)).toBeNull();
  });

  it("asks for the company only when one must be picked", () => {
    expect(accountProblem(ok, null, true)).toBe("Choose the company the account belongs to");
  });

  it("checks name, e-mail and password in order", () => {
    expect(accountProblem({ ...ok, full_name: "   " }, 1, true)).toBe("Enter the person's name");
    expect(accountProblem({ ...ok, email: "asha@" }, 1, true)).toBe("Enter a valid e-mail address");
    expect(accountProblem({ ...ok, email: " asha@1xl.ae " }, 1, true)).toBeNull();
    expect(accountProblem({ ...ok, password: "short1" }, 1, true)).toBe("The password needs at least 10 characters");
    expect(accountProblem({ ...ok, password: "onlyletterswords" }, 1, true)).toBe("The password must mix letters with numbers or symbols");
  });
});
