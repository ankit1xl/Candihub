/* featureos:multi-smtp@1.0.0 */
import { describe, expect, it } from "vitest";
import { ApiError } from "@/lib/api";
import {
  apiErrors, applyProvider, applyRegion, emptyForm, formChanged, hostError, maskUsername, mismatchHost, moveItem,
  ordinal, payloadOf, portAdvice, rankLabel, resultLabel, sameIds, sameSet, scenarioOutcomes, testOutcome,
  validateForm, whoMoved, type MailServer, type Provider,
} from "@/lib/outgoingMail";

const P = (id: string, host: string | null, port: number | null, extra: Partial<Provider> = {}): Provider => ({
  id, label: id, host, port, encryption: host ? "STARTTLS" : null, usernameHint: "", notice: null, tile: { color: "#000", initials: id[0] }, ...extra,
});
const PROVIDERS: Provider[] = [
  P("GMAIL", "smtp.gmail.com", 587),
  P("ZOHO", "smtp.zoho.com", 587, { regions: [{ value: "com", label: "US", host: "smtp.zoho.com" }, { value: "eu", label: "EU", host: "smtp.zoho.eu" }] }),
  P("SENDGRID", "smtp.sendgrid.net", 587),
  P("SES", "email-smtp.us-east-1.amazonaws.com", 587, { hostPattern: "^email-smtp\\.[a-z0-9-]+\\.amazonaws\\.com$",
    regions: [{ value: "eu-west-1", label: "eu-west-1", host: "email-smtp.eu-west-1.amazonaws.com" }] }),
  P("MAILTRAP", "sandbox.smtp.mailtrap.io", 2525),
  P("CUSTOM", null, null),
];

const server = (over: Partial<MailServer> = {}): MailServer => ({
  id: 1, name: "Main relay", priority: 10, enabled: true, provider: "CUSTOM", host: "smtp.example.com", port: 587,
  encryption: "STARTTLS", username: "mailer@example.com", fromName: "Candihub", fromEmail: "no-reply@example.com",
  hasPassword: true, passwordUnreadable: false, status: "WORKING", position: 1, lastSuccessAt: null, lastFailureAt: null,
  lastError: null, consecutiveFailures: 0, createdAt: "2026-12-01T00:00:00Z", updatedAt: "2026-12-01T00:00:00Z", ...over,
});

describe("words", () => {
  it("ranks", () => {
    expect([1, 2, 3, 4, 11, 12, 13, 21, 22, 23].map(ordinal)).toEqual(["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd"]);
    expect([1, 2, 3, null].map(rankLabel)).toEqual(["Primary", "Secondary", "3rd in line", "Not in rotation"]);
  });
  it("masks usernames", () => {
    expect(maskUsername("ops@featureos.app")).toBe("o•••@featureos.app");
    expect(maskUsername("apikey")).toBe("ap•••ey");
    expect(maskUsername("abcd")).toBe("a•••");
    expect(maskUsername(null)).toBe("None");
  });
  it("names results", () => {
    expect(resultLabel({ type: "SETTINGS", ok: null })).toBe("Recorded");
    expect(resultLabel({ type: "FAILOVER", ok: false })).toBe("Moved on");
    expect(resultLabel({ type: "TEST_EMAIL", ok: true })).toBe("Succeeded");
    expect(resultLabel({ type: "DELIVERY_FAILED", ok: false })).toBe("Failed");
  });
});

describe("provider autofill", () => {
  it("fills empty fields and the previous preset's values", () => {
    const f = applyProvider({ ...emptyForm(), host: "" }, "GMAIL", PROVIDERS);
    expect([f.host, f.port, f.encryption]).toEqual(["smtp.gmail.com", "587", "STARTTLS"]);
    const g = applyProvider(f, "MAILTRAP", PROVIDERS);
    expect([g.host, g.port]).toEqual(["sandbox.smtp.mailtrap.io", "2525"]);
  });
  it("never overwrites what was typed", () => {
    const typed = { ...emptyForm(), provider: "GMAIL", host: "relay.mycompany.com", port: "2526", encryption: "SSL_TLS" as const };
    const f = applyProvider(typed, "ZOHO", PROVIDERS);
    expect([f.host, f.port, f.encryption]).toEqual(["relay.mycompany.com", "2526", "SSL_TLS"]);
  });
  it("SendGrid fills the username only when empty", () => {
    expect(applyProvider(emptyForm(), "SENDGRID", PROVIDERS).username).toBe("apikey");
    expect(applyProvider({ ...emptyForm(), username: "me" }, "SENDGRID", PROVIDERS).username).toBe("me");
  });
  it("the region picker writes the host", () => {
    const f = applyRegion({ ...emptyForm(), provider: "ZOHO", host: "smtp.zoho.com" }, "eu", PROVIDERS);
    expect(f.host).toBe("smtp.zoho.eu");
    const s = applyProvider(applyProvider(emptyForm(), "SES", PROVIDERS), "GMAIL", PROVIDERS);
    expect(s.host).toBe("smtp.gmail.com"); // the SES preset host counts as a preset value
  });
  it("warns when the host is not the provider's", () => {
    expect(mismatchHost(PROVIDERS[0], "smtp.office365.com")).toBe("smtp.gmail.com");
    expect(mismatchHost(PROVIDERS[0], "SMTP.gmail.com")).toBeNull();
    expect(mismatchHost(PROVIDERS[3], "email-smtp.ap-south-1.amazonaws.com")).toBeNull();
    expect(mismatchHost(PROVIDERS[1], "smtp.zoho.eu")).toBeNull();
    expect(mismatchHost(PROVIDERS[5], "anything.example.com")).toBeNull();
  });
  it("advises on port and encryption", () => {
    expect(portAdvice("465", "STARTTLS")).toContain("needs SSL/TLS");
    expect(portAdvice("587", "SSL_TLS")).toContain("needs STARTTLS");
    expect(portAdvice("587", "STARTTLS")).toBeNull();
  });
});

describe("validation mirrors the server", () => {
  const good = { ...emptyForm(), name: "Relay", host: "smtp.example.com", username: "u@example.com", password: "pw", fromEmail: "a@example.com" };
  it("accepts a good form", () => expect(validateForm(good, {})).toEqual({}));
  it.each([
    ["smtp://x.example.com", "without smtp://"],
    ["x example.com", "cannot contain spaces"],
    ["smtp.example.com:587", "Port field"],
    ["999.1.1.1", "does not look like"],
    ["", "Enter the server's host name."],
  ])("host %s", (host, words) => expect(hostError(host)).toContain(words));
  it("ports, sender, SendGrid and no encryption", () => {
    expect(validateForm({ ...good, port: "70000" }, {}).port).toBe("Port must be between 1 and 65535.");
    expect(validateForm({ ...good, fromEmail: "nope" }, {}).fromEmail).toBe("That does not look like an email address.");
    expect(validateForm({ ...good, provider: "SENDGRID" }, {}).username).toContain("the word apikey");
    expect(validateForm({ ...good, encryption: "NONE" }, {}).encryption).toContain("only allowed in development");
    expect(validateForm({ ...good, encryption: "NONE" }, { development: true }).encryption).toBeUndefined();
  });
  it("a blank password keeps the stored one, unless the host or username changes", () => {
    const editing = server({ host: "smtp.example.com", username: "u@example.com" });
    expect(validateForm({ ...good, password: "" }, { editing }).password).toBeUndefined();
    expect(validateForm({ ...good, password: "", host: "smtp.other.com" }, { editing }).password).toContain("only ever sent to the host");
    expect(validateForm({ ...good, password: "", username: "v@example.com" }, { editing }).password).toContain("new username");
    expect(validateForm({ ...good, password: "" }, { editing, forTest: true }).password).toContain("a test cannot use the stored one");
  });
});

describe("payloads", () => {
  it("sends only what changed on edit, and the password only when typed", () => {
    const s = server();
    const f = { ...emptyForm(), name: "Main relay", host: "smtp.example.com", port: "2525", username: "mailer@example.com",
      fromName: "Candihub", fromEmail: "no-reply@example.com" };
    expect(payloadOf(f, s)).toEqual({ port: 2525 });
    expect(payloadOf({ ...f, password: "x" }, s)).toEqual({ port: 2525, password: "x" });
    expect(payloadOf(f)).toMatchObject({ name: "Main relay", port: 2525, enabled: true });
  });
  it("knows when the form changed", () => {
    expect(formChanged(emptyForm(), { ...emptyForm(), region: "eu" })).toBe(false);
    expect(formChanged(emptyForm(), { ...emptyForm(), name: "x" })).toBe(true);
  });
  it("reads field errors and a failed check from the API", () => {
    const err = new ApiError(400, "2 fields need attention", "VALIDATION_FAILED", { fields: { host: "Bad host", port: "Bad port", bogus: "x" } });
    expect(apiErrors(err)).toMatchObject({ fields: { host: "Bad host", port: "Bad port" }, summary: "2 fields need attention before this server can be saved." });
    const chk = new ApiError(400, "check failed", "CHECK_FAILED", { reason: "535", classification: "SERVER_FATAL", failedStep: "sign_in" });
    expect(apiErrors(chk).check).toEqual({ reason: "535", classification: "SERVER_FATAL", failedStep: "sign_in" });
    const sent = new ApiError(502, "refused", "EMAIL_SEND_FAILED", { ok: false, reason: "550" });
    expect(testOutcome(sent)).toMatchObject({ ok: false, reason: "550" });
    expect(testOutcome(new Error("x"))).toBeNull();
  });
});

describe("the order", () => {
  it("moves", () => {
    expect(moveItem([1, 2, 3], 2, 0)).toEqual([3, 1, 2]);
    expect(moveItem([1, 2, 3], 0, 5)).toEqual([1, 2, 3]);
    expect(sameIds([1, 2], [1, 2]) && !sameIds([1, 2], [2, 1])).toBe(true);
    expect(sameSet([1, 2], [2, 1]) && !sameSet([1, 2], [1, 3])).toBe(true);
  });
  it("says who moved", () => {
    const a = { id: 1, name: "A" }, b = { id: 2, name: "B" }, c = { id: 3, name: "C" };
    expect(whoMoved([a, b, c], [b, c])).toBe("B is now Primary.");
    expect(whoMoved([a, b, c], [a, c])).toBe("C is now Secondary.");
    expect(whoMoved([a, b, c], [a, b])).toBe("");
  });
});

describe("simulator scenarios", () => {
  const ids = [10, 20, 30, 40];
  it("play out per server", () => {
    expect(scenarioOutcomes("primary_ok", ids)).toEqual({ 10: "OK", 20: "OK", 30: "OK", 40: "OK" });
    expect(scenarioOutcomes("secondary", ids)).toEqual({ 10: "TIMEOUT", 20: "OK", 30: "OK", 40: "OK" });
    expect(scenarioOutcomes("third", ids)).toEqual({ 10: "UNAVAILABLE_421", 20: "AUTH_535", 30: "OK", 40: "OK" });
    expect(scenarioOutcomes("all_but_last", ids)).toEqual({ 10: "TIMEOUT", 20: "AUTH_535", 30: "UNAVAILABLE_421", 40: "OK" });
    expect(scenarioOutcomes("all_fail", ids)).toEqual({ 10: "TIMEOUT", 20: "AUTH_535", 30: "UNAVAILABLE_421", 40: "TLS" });
    expect(scenarioOutcomes("recipient", ids)).toEqual({ 10: "RECIPIENT_550", 20: "OK", 30: "OK", 40: "OK" });
    expect(scenarioOutcomes("custom", ids, { 20: "TLS" })).toEqual({ 10: "OK", 20: "TLS", 30: "OK", 40: "OK" });
  });
});
