/* featureos:scheduled-reports-module@1.0.10 */
// Markup checks for the builder's pieces (rendered to HTML; the browser checks are done by the lead).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { emptyDefinition, type PreviewOut, type ReportDefinition, type ReportOptions } from "@/lib/reports";
import { PeopleWillSee, StepFormat } from "./StepFormat";
import { SaveBar } from "./SaveBar";
import { StepWhen } from "./StepWhen";

vi.mock("react-dom", async (load) => ({ ...(await load<typeof import("react-dom")>()), createPortal: (node: unknown) => node }));

const text = (h: string) => h.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
const noop = () => {};
const def = (p: Partial<ReportDefinition> = {}): ReportDefinition => ({ ...emptyDefinition("Asia/Kolkata"), ...p });
const options = { role: "super_admin", product: "Candihub", products: ["Candihub"], zone: "Asia/Kolkata", zone_label: "India time (UTC+5:30)" } as unknown as ReportOptions;

describe("SaveBar", () => {
  const bar = (p: Partial<Parameters<typeof SaveBar>[0]> = {}) =>
    renderToStaticMarkup(<SaveBar isNew dirty={false} saving={false} status="Nothing is sent until you save." problem={null}
      onCancel={noop} onTest={noop} onSave={noop} {...p} />);

  it("offers Save and turn on for a new report, and never a Next", () => {
    const t = text(bar());
    expect(t).toContain("Save and turn on");
    expect(t).toContain("Send a test…");
    expect(t).toContain("Cancel");
    expect(t).not.toContain("Next");
  });
  it("disables Save changes on an unchanged report and says why", () => {
    const h = bar({ isNew: false });
    expect(text(h)).toContain("Save changes");
    expect(h).toMatch(/<button[^>]*disabled=""[^>]*aria-describedby="rp-save-why"/);
    expect(text(h)).toContain("Nothing has changed since it was saved.");
  });
  it("shows a problem with the action that clears it", () => {
    const t = text(bar({ problem: { text: "Not saved, because 2 things need fixing, first in step 2.", action: { label: "Go to step 2", onClick: noop } } }));
    expect(t).toContain("Not saved, because 2 things need fixing");
    expect(t).toContain("Go to step 2");
  });
});

describe("StepFormat", () => {
  const preview = {
    people_will_see: "Weekly hiring summary · 9 Nov – 15 Nov 2026", subject_notes: [], summary_line: "Weekly on Monday at 9:00 AM · PDF + Excel",
    warnings: [], attach_ok: true,
  } as unknown as PreviewOut;

  it("puts the name above the subject, with counters and People will see", () => {
    const h = renderToStaticMarkup(<StepFormat def={def({ name: "Weekly hiring summary" })} update={noop} errors={{}} preview={preview} excelNote={null} />);
    const t = text(h);
    expect(h.indexOf('id="rp-name"')).toBeLessThan(h.indexOf('id="rp-subject"'));
    expect(t).toContain("21/120");
    expect(t).toContain("0/150");
    expect(t).toContain("People will see:");
    expect(h).toContain("<mark>· 9 Nov – 15 Nov 2026</mark>");
    expect(t).toContain("In the list it will read: Weekly on Monday at 9:00 AM · PDF + Excel");
    expect(t).not.toContain("Next");
  });
  it("shows the format error beside the formats", () => {
    const t = text(renderToStaticMarkup(<StepFormat def={def()} update={noop} errors={{ formats: "Choose PDF, Excel or both." }} preview={null} excelNote={null} />));
    expect(t).toContain("Choose PDF, Excel or both.");
  });
  it("sets apart only what is added to the typed words", () => {
    expect(renderToStaticMarkup(<PeopleWillSee text="[Test] Daily intake · Mon 16 Nov 2026" base="Daily intake" />))
      .toBe('<span><mark>[Test]</mark> <span class="text-foreground">Daily intake</span> <mark>· Mon 16 Nov 2026</mark></span>');
    expect(renderToStaticMarkup(<PeopleWillSee text="Something else" base="Daily intake" />)).toBe("<span>Something else</span>");
  });
});

describe("StepWhen", () => {
  const when = (p: Partial<Parameters<typeof StepWhen>[0]> = {}) =>
    text(renderToStaticMarkup(<StepWhen def={def()} update={noop} onCadence={noop} notice={null} options={options} nextRuns={null} nextLoading={false} errors={{}} {...p} />));

  it("lists the next three emails with what each covers", () => {
    const t = when({
      def: def({ schedule: { ...emptyDefinition("Asia/Kolkata").schedule, cadence: "weekly", weekdays: [1], time: "09:00" } }),
      nextRuns: [
        { at: "2026-11-16T03:30:00Z", display: "Mon 16 Nov 2026, 9:00 AM" },
        { at: "2026-11-23T03:30:00Z", display: "Mon 23 Nov 2026, 9:00 AM" },
        { at: "2026-11-30T03:30:00Z", display: "Mon 30 Nov 2026, 9:00 AM" },
      ],
    });
    expect(t).toContain("Next 3 emails");
    expect(t).toContain("Mon 16 Nov 2026, 9:00 AM");
    expect(t).toContain("covers 9 Nov – 15 Nov 2026");
    expect(t).toContain("Mon 30 Nov 2026, 9:00 AM");
    expect(t).toContain("India time (UTC+5:30)");
  });
  it("shows the day of the month for a monthly report, and a note past the 28th", () => {
    const t = when({ def: def({ schedule: { ...emptyDefinition("Asia/Kolkata").schedule, cadence: "monthly", month_day: 31 } }) });
    expect(t).toContain("Day of the month");
    expect(t).toContain("The 31st");
  });
});
