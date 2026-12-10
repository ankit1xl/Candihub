// featureos:mail-summary@1.0.0
// Builds the zone → country table for emailSchedule.ts from tzdata's zone.tab and the links in tzdata.zi.
// node gen_countries.mjs <tzdata zoneinfo dir> <out file>
import fs from "node:fs";
import path from "node:path";

const [dir, out] = process.argv.slice(2);
const tab = fs.readFileSync(path.join(dir, "zone.tab"), "utf8");
const zi = fs.readFileSync(path.join(dir, "tzdata.zi"), "utf8");
const zoneCC = new Map();
const links = new Set();
for (const line of tab.split("\n")) {
  if (!line || line.startsWith("#")) continue;
  const [cc, , zone] = line.split("\t");
  zoneCC.set(zone, cc);
}
const REGIONS = ["Africa", "America", "Antarctica", "Arctic", "Asia", "Atlantic", "Australia", "Europe", "Indian", "Pacific"];
for (const line of zi.split("\n")) {
  if (!line.startsWith("L ")) continue;
  const [, target, link] = line.trim().split(" ");
  if (!REGIONS.includes(link.split("/")[0])) continue;
  if (zoneCC.has(link)) continue;
  if (zoneCC.has(target)) { zoneCC.set(link, zoneCC.get(target)); links.add(link); }
}
// Make sure every name Node's ICU lists is covered.
const missing = Intl.supportedValuesOf("timeZone").filter((z) => !zoneCC.has(z));
console.error("missing from table:", missing.join(" "));

const dn = new Intl.DisplayNames(["en"], { type: "region" });
const FIX = {
  CD: "DR Congo", CG: "Congo", MM: "Myanmar", HK: "Hong Kong", MO: "Macao", GB: "United Kingdom", US: "United States",
  PS: "Palestine", VA: "Vatican City", FM: "Micronesia", KR: "South Korea", KP: "North Korea", TL: "Timor-Leste",
  UM: "US Outlying Islands", BQ: "Caribbean Netherlands", SH: "Saint Helena", AQ: "Antarctica",
};
const codes = [...new Set(zoneCC.values())].sort();
const names = Object.fromEntries(codes.map((c) => [c, FIX[c] ?? dn.of(c)]));

const byRegion = {};
for (const [zone, cc] of [...zoneCC.entries()].sort()) {
  const i = zone.indexOf("/");
  const region = zone.slice(0, i), rest = zone.slice(i + 1);
  (byRegion[region] ??= []).push(`${rest}${links.has(zone) ? "=" : ":"}${cc}`);
}
let ts = "const COUNTRY_NAMES: Record<string, string> = {\n";
let line = " ";
for (const c of codes) {
  const piece = ` ${c}: ${JSON.stringify(names[c])},`;
  if (line.length + piece.length > 118) { ts += line + "\n"; line = " "; }
  line += piece;
}
ts += line + "\n};\n";
ts += "// Region → \"City:CC …\" from zone.tab; \"Old=CC\" marks an old name (a link) that still points at the same place.\n";
ts += "const ZONE_COUNTRY: Record<string, string> = {\n";
for (const r of Object.keys(byRegion)) {
  ts += `  ${r}:\n`;
  let parts = [], cur = "";
  for (const item of byRegion[r]) {
    if (cur.length + item.length + 1 > 104) { parts.push(cur); cur = ""; }
    cur += (cur ? " " : "") + item;
  }
  if (cur) parts.push(cur);
  ts += parts.map((p, k) => `    ${JSON.stringify(p + (k < parts.length - 1 ? " " : ""))}`).join(" +\n") + ",\n";
}
ts += "};\n";
fs.writeFileSync(out, ts);
console.error(zoneCC.size, "zones,", codes.length, "countries,", ts.length, "bytes");
