/* featureos:export-anywhere@1.0.1 */
/** Parquet with hyparquet-writer: a real typed schema (INT64, DOUBLE, BOOLEAN, BYTE_ARRAY UTF8,
 *  TIMESTAMP(MICROS, UTC)), real nulls, field names as column names and the screen labels, time zone and filter
 *  summary in the key-value metadata. Snappy is built in; Zstandard and gzip compressors are supplied. */
import type { Dataset, ExportOptions, ParquetCompression, Value } from "../types";
import { summaryPairs } from "../values";

type Compressor = (input: Uint8Array) => Uint8Array;
let extra: () => Promise<{ ZSTD?: Compressor; GZIP?: Compressor }> = async () => ({});
export function setParquetCompressors(load: typeof extra) {
  extra = load;
}

const CODEC: Record<ParquetCompression, "SNAPPY" | "ZSTD" | "GZIP" | "UNCOMPRESSED"> = {
  snappy: "SNAPPY", zstd: "ZSTD", gzip: "GZIP", none: "UNCOMPRESSED",
};
export const ROW_GROUP = 1_000_000;

export async function parquet(ds: Dataset, opts: ExportOptions): Promise<Uint8Array> {
  const { parquetWriteBuffer } = await import("hyparquet-writer");
  const codec = CODEC[opts.compression];
  const compressors = codec === "ZSTD" || codec === "GZIP" ? await extra() : {};
  if ((codec === "ZSTD" && !compressors.ZSTD) || (codec === "GZIP" && !compressors.GZIP)) throw new Error(`${opts.compression} is not available`);

  const schema: Record<string, unknown>[] = [{ name: "root", num_children: ds.columns.length }];
  const columnData = ds.columns.map((c, i) => {
    const raw = ds.rows.map((r) => r[i] ?? null);
    const name = c.key;
    switch (c.type) {
      case "int":
        schema.push({ name, type: "INT64", repetition_type: "OPTIONAL" });
        return { name, data: raw.map((v) => (v === null ? null : BigInt(Math.trunc(Number(v))))) };
      case "number":
      case "percent":
        schema.push({ name, type: "DOUBLE", repetition_type: "OPTIONAL" });
        return { name, data: raw.map((v) => (v === null ? null : Number(v))) };
      case "bool":
        schema.push({ name, type: "BOOLEAN", repetition_type: "OPTIONAL" });
        return { name, data: raw.map((v) => (v === null ? null : Boolean(v))) };
      case "datetime":
        schema.push({ name, type: "INT64", repetition_type: "OPTIONAL", logical_type: { type: "TIMESTAMP", isAdjustedToUTC: true, unit: "MICROS" } });
        return { name, data: raw.map((v) => (v === null ? null : BigInt(new Date(String(v)).getTime()) * 1000n)) };
      default:
        schema.push({ name, type: "BYTE_ARRAY", converted_type: "UTF8", repetition_type: "OPTIONAL", logical_type: { type: "STRING" } });
        return { name, data: raw.map((v: Value) => (v === null ? null : Array.isArray(v) ? v.join("; ") : String(v))) };
    }
  });

  const kvMetadata = [
    { key: "candihub.labels", value: JSON.stringify(Object.fromEntries(ds.columns.map((c) => [c.key, c.label]))) },
    { key: "candihub.timezone", value: ds.summary.timezone },
    { key: "candihub.source", value: ds.source.name },
  ];
  if (opts.cover) kvMetadata.push({ key: "candihub.export_info", value: summaryPairs(ds.summary, "iso").map(([k, v]) => `${k}: ${v}`).join("\n") });

  const buf = parquetWriteBuffer({
    columnData: columnData as never,
    schema: schema as never,
    codec,
    compressors: compressors as never,
    rowGroupSize: ROW_GROUP,
    kvMetadata,
    createdBy: "Candihub",
  });
  return new Uint8Array(buf);
}
