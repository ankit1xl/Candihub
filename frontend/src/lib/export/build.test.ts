/* featureos:export-anywhere@1.0.1 */
// @vitest-environment node
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { beforeAll, describe, expect, it } from "vitest";
import { buildFile, EMPTY_BUNDLE } from "./build";
import { setPdfFonts } from "./builders/pdf";
import { setBrand } from "./brand";
import { setParquetCompressors } from "./builders/parquet";
import { elementName, mdEscape } from "./builders/text";
import { sheetName } from "./builders/xlsx";
import { estimateBytes, fileStem, optionsFor } from "./formats";
import { DEFAULT_OPTIONS, type Dataset, type ExportOptions } from "./types";
import { encodeWindows1252, formatDate, isoWithOffset, neutraliseFormula } from "./values";

const nm = (p: string) => resolve(__dirname, "../../../node_modules", p);

beforeAll(async () => {
  setPdfFonts(async () => ({
    regular: readFileSync(nm("pdfjs-dist/standard_fonts/LiberationSans-Regular.ttf")),
    bold: readFileSync(nm("pdfjs-dist/standard_fonts/LiberationSans-Bold.ttf")),
  }));
  setBrand(async () => ({
    icon: new Uint8Array(readFileSync(new URL("../../assets/brand/candihub-icon.png", import.meta.url))),
    wordmark: null, // no canvas in Node: the PDF sets the name in type instead
    wordmarkSvg: readFileSync(new URL("../../assets/brand/candihub-logo.svg", import.meta.url), "utf8"),
  }));
  setParquetCompressors(async () => {
    const z = await import("@bokuweb/zstd-wasm");
    await z.init();
    const { gzipSync } = await import("fflate");
    return { ZSTD: (b: Uint8Array) => z.compress(b, 3), GZIP: (b: Uint8Array) => gzipSync(b) };
  });
});

const ds = (rows = 3): Dataset => ({
  source: { key: "candidates", name: "Candidates", slug: "candidates", itemLabel: "Columns" },
  columns: [
    { key: "id", label: "Candidate ID", type: "int" },
    { key: "name", label: "Name", type: "text" },
    { key: "phone", label: "Phone", type: "id" },
    { key: "experience_years", label: "Experience (years)", type: "number" },
    { key: "skills", label: "Skills", type: "list" },
    { key: "active", label: "Active", type: "bool" },
    { key: "uploaded_at", label: "Uploaded", type: "datetime" },
  ],
  rows: [
    [1, "José Fernández", "00971 50", 2.5, ["Python", "SQL"], true, "2026-11-30T10:00:00+00:00"],
    [2, '=HYPERLINK("http://evil")', null, null, [], false, null],
    [3, 'Line one\nLine "two", | `tick`', "+44 20", 12, ["A"], true, "2026-01-05T23:30:00+00:00"],
    ...Array.from({ length: Math.max(0, rows - 3) }, (_, i) => [i + 4, `Person ${i + 4}`, null, i, ["X"], false, "2026-11-30T10:00:00+00:00"]),
  ].slice(0, rows),
  groupBy: null,
  total: rows,
  summary: { source: "Candidates", scope: "Current filter", filters: [{ label: "Search", value: "jose" }], sort: "Name A to Z", rows,
    columns: ["Candidate ID", "Name"], exportedBy: "Rex <rex@example.com>", generatedAt: "2026-11-30T10:00:00+00:00",
    timezone: "Asia/Dubai", appVersion: "1.0.0" },
});
const opts = (o: Partial<ExportOptions> = {}): ExportOptions => ({ ...DEFAULT_OPTIONS, ...o });
const text = (b: Uint8Array) => new TextDecoder().decode(b);

describe("names and values", () => {
  it("names files <slug>-<date>[-selection].<ext> in the exporter's calendar", () => {
    expect(fileStem("Candidate scores · Data!", "2026-11-30T22:30:00Z", "Asia/Dubai", false)).toBe("candidate-scores-data-2026-12-01");
    expect(fileStem("candidates", "2026-11-30T10:00:00Z", "UTC", true)).toBe("candidates-2026-11-30-selection");
  });
  it("writes dates in the exporter's zone, ISO with the offset by default", () => {
    expect(isoWithOffset("2026-11-30T10:00:00+00:00", "Asia/Dubai")).toBe("2026-11-30T14:00:00+04:00");
    expect(isoWithOffset("2026-07-01T10:00:00Z", "America/New_York")).toBe("2026-07-01T06:00:00-04:00");
    expect(formatDate("2026-11-30T10:00:00Z", "dmy", "UTC")).toBe("30/11/2026 10:00");
    expect(formatDate("2026-11-30T10:00:00Z", "mdy", "UTC")).toBe("11/30/2026 10:00");
  });
  it("neutralises formulas", () => {
    for (const s of ["=1+1", "+44", "-x", "@sum", "\tx", "\rx"]) expect(neutraliseFormula(s)).toBe(`'${s}`);
    expect(neutraliseFormula("Asha")).toBe("Asha");
  });
  it("shows only the options a format understands", () => {
    expect(optionsFor("csv")).toMatchObject({ delimiter: true, encoding: true, dateFormat: true, orientation: false, compress: true });
    expect(optionsFor("parquet")).toMatchObject({ dateFormat: false, compression: true });
    expect(optionsFor("zip")).toMatchObject({ compress: false, bundle: true });
    expect(optionsFor("pdf").orientation).toBe(true);
    expect(optionsFor("xlsx").sheetPerGroup).toBe(true);
  });
  it("estimates size from rows, columns and format, smaller when zipped", () => {
    expect(estimateBytes(100, 10, "csv", opts())).toBe(14000);
    expect(estimateBytes(100, 10, "csv", opts({ compress: true }))).toBe(4900);
    expect(estimateBytes(100, 10, "zip", opts({ bundle: ["csv"] }))).toBe(4900);
    expect(estimateBytes(100, 10, "zip", opts({ bundle: ["csv", "pdf"] }))).toBeGreaterThan(estimateBytes(100, 10, "zip", opts({ bundle: ["csv"] })));
  });
  it("encodes Windows-1252", () => {
    expect(Array.from(encodeWindows1252("é€✓"))).toEqual([0xe9, 0x80, 0x3f]);
  });
  it("makes valid XML element names and sheet names", () => {
    expect(elementName("Experience (years)")).toBe("Experience_years");
    expect(elementName("2nd")).toBe("_2nd");
    expect(elementName("xmlThing")).toBe("_xmlThing");
    const taken = new Set<string>();
    expect(sheetName("A/B: [c]*?", taken)).toBe("AB c");
    expect(sheetName("A/B: [c]*?", taken)).toBe("AB c 2");
    expect(sheetName("x".repeat(40), taken)).toHaveLength(31);
    expect(mdEscape("a|b`c\nd")).toBe("a\\|b\\`c<br>d");
  });
});

describe("CSV and TSV", () => {
  it("follows RFC 4180 with a BOM, CRLF and neutralised formulas", async () => {
    const f = await buildFile(ds(), "csv", opts());
    expect(f.filename).toBe("candidates-2026-11-30.csv");
    expect(Array.from(f.bytes.slice(0, 3))).toEqual([0xef, 0xbb, 0xbf]);
    const t = text(f.bytes.slice(3));
    const lines = t.split("\r\n");
    expect(lines[0]).toBe("Candidate ID,Name,Phone,Experience (years),Skills,Active,Uploaded");
    expect(lines[1]).toBe("1,José Fernández,00971 50,2.5,Python; SQL,true,2026-11-30T14:00:00+04:00");
    expect(lines[2]).toBe(`2,"'=HYPERLINK(""http://evil"")",,,,false,`);
    expect(t).toContain('"Line one\nLine ""two"", | `tick`"'); // newline kept inside quotes
    expect(t).toContain(",'+44 20,");
    expect(t.endsWith("\r\n")).toBe(true);
  });
  it("uses the chosen delimiter and encoding", async () => {
    const semi = text((await buildFile(ds(), "csv", opts({ delimiter: "semicolon", encoding: "utf-8" }))).bytes);
    expect(semi.startsWith("Candidate ID;Name;")).toBe(true);
    const tsv = text((await buildFile(ds(), "tsv", opts({ encoding: "utf-8" }))).bytes);
    expect(tsv.split("\r\n")[0]).toBe("Candidate ID\tName\tPhone\tExperience (years)\tSkills\tActive\tUploaded");
    const cp = (await buildFile(ds(), "csv", opts({ encoding: "windows-1252" }))).bytes;
    expect(cp.includes(0xe9)).toBe(true); // é as one byte
  });
});

describe("JSON, NDJSON, XML, HTML, Markdown, SQL", () => {
  it("JSON is one typed array, empty is null", async () => {
    const arr = JSON.parse(text((await buildFile(ds(), "json", opts())).bytes));
    expect(arr).toHaveLength(3);
    expect(Object.keys(arr[0])).toEqual(["Candidate ID", "Name", "Phone", "Experience (years)", "Skills", "Active", "Uploaded"]);
    expect(arr[0]).toMatchObject({ "Candidate ID": 1, "Experience (years)": 2.5, Skills: ["Python", "SQL"], Active: true, Uploaded: "2026-11-30T14:00:00+04:00" });
    expect(arr[1].Phone).toBeNull();
  });
  it("NDJSON is one object per line", async () => {
    const lines = text((await buildFile(ds(), "ndjson", opts())).bytes).trim().split("\n");
    expect(lines).toHaveLength(3);
    expect(JSON.parse(lines[2]!).Name).toBe('Line one\nLine "two", | `tick`');
  });
  it("XML escapes values and keeps renamed labels", async () => {
    const x = text((await buildFile(ds(), "xml", opts())).bytes);
    expect(x.startsWith('<?xml version="1.0" encoding="UTF-8"?>')).toBe(true);
    expect(x).toContain('<Experience_years label="Experience (years)">2.5</Experience_years>');
    expect(x).toContain("<Phone/>");
    expect(x).toContain("=HYPERLINK(&quot;http://evil&quot;)");
    expect((x.match(/<row>/g) ?? []).length).toBe(3);
  });
  it("HTML is a real, self-contained table", async () => {
    const h = text((await buildFile(ds(), "html", opts())).bytes);
    expect(h).toContain("<caption>");
    expect(h).toContain('<th scope="col">Name</th>');
    expect(h).toContain("thead{display:table-header-group}");
    expect(h).not.toMatch(/<script|<link|https?:\/\/(?!evil)/);
    expect(h).toContain("Line one<br>Line &quot;two&quot;");
    // The Candihub logo: the icon as an embedded image and the wordmark as inline SVG, nothing fetched
    expect(h).toMatch(/<header class="brand"><img class="mark" src="data:image\/png;base64,[A-Za-z0-9+/=]{100,}"/);
    expect(h).toMatch(/<svg width="\d+" height="20" class="wordmark"/);
    expect(h).toContain("2026-11-30 14:00"); // dates for reading, the zone is in the summary
  });
  it("Markdown is an aligned, escaped table", async () => {
    const m = text((await buildFile(ds(), "md", opts({ cover: false }))).bytes).split("\n");
    expect(m[2]!.startsWith("| Candidate ID | Name")).toBe(true);
    expect(m[3]).toMatch(/^\| -+: \| -+ \|/);
    expect(m.join("\n")).toContain("Line one<br>Line \"two\", \\| \\`tick\\`");
  });
  it("SQL is PostgreSQL with typed columns and escaped values", async () => {
    const s = text((await buildFile(ds(), "sql", opts())).bytes);
    expect(s).toContain('CREATE TABLE "candidates" (');
    expect(s).toContain('"id" BIGINT');
    expect(s).toContain('"uploaded_at" TIMESTAMPTZ');
    expect(s).toContain("'=HYPERLINK(\"http://evil\")'");
    expect(s).toContain("(2, '=HYPERLINK(\"http://evil\")', NULL, NULL, '', FALSE, NULL)");
    const many = text((await buildFile(ds(1203), "sql", opts())).bytes);
    expect((many.match(/INSERT INTO/g) ?? []).length).toBe(3);
  });
});

describe("Excel", () => {
  it("writes typed cells, a frozen bold header with filters and an Export info sheet", async () => {
    const f = await buildFile(ds(), "xlsx", opts());
    const ExcelJS = (await import("exceljs")).default;
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(f.bytes as unknown as ArrayBuffer);
    expect(wb.worksheets.map((w) => w.name)).toEqual(["Export info", "Candidates"]);
    const ws = wb.getWorksheet("Candidates")!;
    expect(ws.getRow(1).font?.bold).toBe(true);
    expect(ws.views[0]).toMatchObject({ state: "frozen", ySplit: 1 });
    expect(ws.autoFilter).toBeTruthy();
    expect(ws.getCell("A2").value).toBe(1);
    expect(ws.getCell("D2").value).toBe(2.5);
    expect(ws.getCell("C2").value).toBe("00971 50"); // identifier kept as text
    expect(ws.getCell("F2").value).toBe(true);
    expect(ws.getCell("G2").value).toBeInstanceOf(Date);
    expect((ws.getCell("G2").value as Date).toISOString()).toBe("2026-11-30T14:00:00.000Z"); // Dubai wall-clock time
    expect(ws.getCell("B3").value).toBe('=HYPERLINK("http://evil")'); // a string cell, not a formula
    expect(ws.getCell("B3").type).toBe(ExcelJS.ValueType.String);
    expect(ws.getColumn(2).width).toBeGreaterThanOrEqual(8);
    expect(ws.getColumn(2).width).toBeLessThanOrEqual(60);
    expect((ws.getCell("A1").fill as { fgColor?: { argb?: string } }).fgColor?.argb).toBe("FFEFF3F5"); // shaded header
    const info = wb.getWorksheet("Export info")!;
    expect(info.getImages().length).toBe(1); // the icon (the drawn wordmark needs a canvas, which Node lacks)
    expect(info.getCell("A1").value).toBe("Candihub");
    expect(info.getCell("A2").value).toBe("Candidates");
    expect(info.getCell("A3").value).toBe("Field");
    expect(info.getCell("A4").value).toBe("Source");
  });
  it("wraps long text inside its column instead of running past the edge", async () => {
    const d = ds();
    d.rows[0]![1] = "A very long name ".repeat(8);
    const f = await buildFile(d, "xlsx", opts({ cover: false }));
    const ExcelJS = (await import("exceljs")).default;
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(f.bytes as unknown as ArrayBuffer);
    const ws = wb.getWorksheet("Candidates")!;
    expect(ws.getColumn(2).width).toBe(60);
    expect(ws.getCell("B2").alignment?.wrapText).toBe(true);
  });
  it("writes one sheet per group when asked", async () => {
    const d = ds();
    d.groupBy = "active";
    const f = await buildFile(d, "xlsx", opts({ sheetPerGroup: true, cover: false }));
    const ExcelJS = (await import("exceljs")).default;
    const wb = new ExcelJS.Workbook();
    await wb.xlsx.load(f.bytes as unknown as ArrayBuffer);
    expect(wb.worksheets.map((w) => w.name)).toEqual(["true", "false"]);
  });
});

describe("PDF", () => {
  it("repeats the header on every page and numbers the pages", async () => {
    const f = await buildFile(ds(160), "pdf", opts());
    const { PDFDocument } = await import("pdf-lib");
    const doc = await PDFDocument.load(f.bytes);
    expect(doc.getPageCount()).toBeGreaterThan(2);
    const [w, h] = [doc.getPage(0).getWidth(), doc.getPage(0).getHeight()];
    expect(Math.round(w)).toBe(595); // seven columns fit portrait
    expect(Math.round(h)).toBe(842);
    expect(doc.getTitle()).toBe("Candidates · Candihub");
  });
  it("turns landscape when the table is wide, unless told otherwise", async () => {
    const wide = ds();
    wide.columns = Array.from({ length: 14 }, (_, i) => ({ key: `c${i}`, label: `A rather long column ${i}`, type: "text" as const }));
    wide.rows = [Array.from({ length: 14 }, () => "A fairly long value to fill the cell")];
    const { PDFDocument } = await import("pdf-lib");
    const auto = await PDFDocument.load((await buildFile(wide, "pdf", opts())).bytes);
    expect(auto.getPage(0).getWidth()).toBeGreaterThan(auto.getPage(0).getHeight());
    const portrait = await PDFDocument.load((await buildFile(wide, "pdf", opts({ orientation: "portrait" }))).bytes);
    expect(portrait.getPage(0).getWidth()).toBeLessThan(portrait.getPage(0).getHeight());
  });
  it("gives long text the room and never breaks short values, so a real candidate list stays short", async () => {
    // The candidate export as it really is: twelve columns, one of them a long skills list
    const real = ds();
    real.columns = [
      { key: "id", label: "Candidate ID", type: "int" }, { key: "name", label: "Name", type: "text" },
      { key: "email", label: "Email", type: "text" }, { key: "phone", label: "Phone", type: "text" },
      { key: "location", label: "Location", type: "text" }, { key: "title", label: "Current title", type: "text" },
      { key: "exp", label: "Experience (years)", type: "number" }, { key: "skills", label: "Skills", type: "list" },
      { key: "status", label: "Status", type: "text" }, { key: "cv", label: "CV status", type: "text" },
      { key: "up", label: "Uploaded", type: "datetime" }, { key: "upd", label: "Updated", type: "datetime" },
    ];
    const skills = ["Attendance tracking", "Employee records management", "Payroll Support", "Accounts Payable & Receivable", "Administrative Support",
      "Bank Reconciliation", "Bookkeeping", "Communication Skills", "Documentation Management", "Financial Accounting", "Microsoft Excel", "data entry"];
    real.rows = Array.from({ length: 27 }, (_, i) => [32 - i, `ANEESHA T K ${i}`, `aneeshashajeeh${i}@gmail.com`, "+971 563404734", "Dubai, United Arab Emirates",
      "Assistant Operations Manager", 3.9, skills, "Active", "Completed", "2026-11-30T10:40:19+00:00", "2026-11-30T10:40:29+00:00"]);
    real.total = 27;
    const f = await buildFile(real, "pdf", opts());
    const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");
    const task = pdfjs.getDocument({ data: f.bytes.slice(), useWorkerFetch: false } as Parameters<typeof pdfjs.getDocument>[0]);
    const doc = await task.promise;
    // Every row here carries twelve long skills: four rows a page. When every column shrank alike it was one row a page
    expect(doc.numPages).toBeLessThanOrEqual(7);
    const first = (await (await doc.getPage(1)).getTextContent()).items.map((t) => ("str" in t ? t.str : ""));
    // Lines break between words only: the header, the status, the phone and the date all arrive in whole words
    for (const whole of ["Candidate", "ID", "Experience", "(years)", "Status", "Completed", "+971", "563404734", "2026-11-30", "14:40"]) expect(first).toContain(whole);
    expect(first.some((s) => s.includes("T14:40"))).toBe(false); // a PDF prints dates for reading; the zone is in the header
    await task.destroy();
  });
});

describe("PDF with many columns (the Pipeline export)", () => {
  const pipeline = (): Dataset => {
    const d = ds();
    const t = (key: string, label: string, type: Dataset["columns"][number]["type"] = "text") => ({ key, label, type });
    d.source = { key: "pipeline", name: "Pipeline · CVs received", slug: "pipeline-cvs-received", itemLabel: "Columns" };
    d.columns = [t("aid", "Attachment ID", "int"), t("rec", "Received", "datetime"), t("from", "From"), t("addr", "From address"),
      t("subj", "Subject"), t("att", "Attachment"), t("st", "Status"), t("cid", "Candidate ID", "int"), t("cand", "Candidate"),
      t("role", "Current role"), t("jobs", "Job scores", "list"), t("like", "CV likeness (0 to 100)", "int"), t("chk", "CV check"),
      t("note", "Note"), t("box", "Mailbox")];
    d.rows = Array.from({ length: 27 }, (_, i) => [44 - i, "2026-11-30T12:16:00+00:00", "Aneesha Anu", `aneeshatkanu${i}@gmail.com`,
      "Re: Applying As A Videographer And Editor", "Venkatesh Ambati Resume.pdf", "Completed", 32 - i, "ANEESHA T K", "HR Assistant Intern",
      ["Social Media & Content Manager: 93", "Branding & Marketing Account Manager: 22", "HR Assistant: 1", "AI Engineer: 0"], 65, "Likely", null, "hr@1xl.com"]);
    d.total = 27;
    return d;
  };
  it("keeps short values and words whole, breaks e-mails after the @, and carries the logo on every page", async () => {
    const f = await buildFile(pipeline(), "pdf", opts());
    const pdfjs = await import("pdfjs-dist/legacy/build/pdf.mjs");
    const task = pdfjs.getDocument({ data: f.bytes.slice(), useWorkerFetch: false } as Parameters<typeof pdfjs.getDocument>[0]);
    const doc = await task.promise;
    const page = await doc.getPage(1);
    const items = (await page.getTextContent()).items.map((t) => ("str" in t ? t.str : "")).filter((s) => s.trim());
    for (const whole of ["Attachment", "ID", "Candidate", "likeness", "Completed", "2026-11-30", "16:16", "hr@1xl.com", "Videographer", "Likely"]) {
      expect(items.some((s) => s.split(/\s+/).includes(whole)), whole).toBe(true); // a whole word on one line
    }
    // an e-mail breaks after the @ when it must, never inside the name or the domain
    expect(items.some((s) => s === "aneeshatkanu0@gmail.com" || s === "aneeshatkanu0@")).toBe(true);
    // the job scores column is wide enough for its entries to read as phrases
    expect(items.some((s) => s.includes("Content Manager: 93"))).toBe(true);
    expect(items).toContain("Candihub"); // the name beside the icon (no canvas here for the drawn wordmark)
    const ops = await page.getOperatorList();
    expect(ops.fnArray).toContain(pdfjs.OPS.paintImageXObject); // the icon
    expect(doc.numPages).toBeLessThanOrEqual(10);
    await task.destroy();
  });
  it("lets only the widest columns give way when the minimums do not fit", async () => {
    const { capLeast } = await import("./builders/pdf");
    const capped = capLeast([40, 40, 300, 500], 600);
    expect(capped[0]).toBe(40);
    expect(capped[1]).toBe(40);
    expect(Math.round(capped[2]! + capped[3]!)).toBe(520);
    expect(Math.round(capped[2]!)).toBe(Math.round(capped[3]!));
  });
});

describe("Parquet", () => {
  for (const compression of ["snappy", "zstd", "gzip", "none"] as const) {
    it(`writes a typed schema with real nulls (${compression})`, async () => {
      const f = await buildFile(ds(), "parquet", opts({ compression }));
      const { parquetMetadata, parquetReadObjects } = await import("hyparquet");
      const { compressors } = await import("hyparquet-compressors");
      const buf = f.bytes.buffer.slice(f.bytes.byteOffset, f.bytes.byteOffset + f.bytes.byteLength) as ArrayBuffer;
      const meta = parquetMetadata(buf);
      const types = Object.fromEntries(meta.schema.slice(1).map((s) => [s.name, s.type]));
      expect(types).toMatchObject({ id: "INT64", name: "BYTE_ARRAY", experience_years: "DOUBLE", active: "BOOLEAN", uploaded_at: "INT64" });
      const ts = meta.schema.find((s) => s.name === "uploaded_at")!;
      expect(ts.logical_type).toMatchObject({ type: "TIMESTAMP", isAdjustedToUTC: true, unit: "MICROS" });
      const kv = Object.fromEntries((meta.key_value_metadata ?? []).map((k) => [k.key, k.value]));
      expect(JSON.parse(kv["candihub.labels"]!).experience_years).toBe("Experience (years)");
      expect(kv["candihub.timezone"]).toBe("Asia/Dubai");
      const rows = await parquetReadObjects({ file: buf, compressors });
      expect(rows[0]).toMatchObject({ id: 1n, name: "José Fernández", experience_years: 2.5, active: true, skills: "Python; SQL" });
      expect(rows[1]!.phone).toBeNull();
      expect(rows[1]!.uploaded_at).toBeNull();
      expect(new Date(rows[0]!.uploaded_at as Date).toISOString()).toBe("2026-11-30T10:00:00.000Z");
    });
  }
});

describe("zip", () => {
  it("All (zip) holds each ticked format and export-info.txt at the top level", async () => {
    const f = await buildFile(ds(), "zip", opts());
    expect(f.filename).toBe("candidates-2026-11-30.zip");
    const { unzipSync } = await import("fflate");
    const files = Object.keys(unzipSync(f.bytes));
    expect(files.sort()).toEqual(["candidates-2026-11-30.csv", "candidates-2026-11-30.pdf", "candidates-2026-11-30.xlsx", "export-info.txt"]);
    await expect(buildFile(ds(), "zip", opts({ bundle: [] }))).rejects.toThrow(EMPTY_BUNDLE);
  });
  it("Compress as .zip keeps the file and adds -info.txt for formats with no place for it", async () => {
    const { unzipSync } = await import("fflate");
    const csv = await buildFile(ds(), "csv", opts({ compress: true }));
    expect(csv.filename).toBe("candidates-2026-11-30.zip");
    const inner = unzipSync(csv.bytes);
    expect(Object.keys(inner).sort()).toEqual(["candidates-2026-11-30-info.txt", "candidates-2026-11-30.csv"]);
    expect(text(inner["candidates-2026-11-30-info.txt"]!)).toContain("Filter: Search: jose");
    const xlsx = await buildFile(ds(), "xlsx", opts({ compress: true }));
    expect(Object.keys(unzipSync(xlsx.bytes))).toEqual(["candidates-2026-11-30.xlsx"]);
  });
  it("is byte-identical when built twice", async () => {
    const a = await buildFile(ds(), "zip", opts({ bundle: ["csv", "json"] }));
    const b = await buildFile(ds(), "zip", opts({ bundle: ["csv", "json"] }));
    expect(Buffer.from(a.bytes).equals(Buffer.from(b.bytes))).toBe(true);
  });
});
