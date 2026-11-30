/* featureos:sign-in-code@1.0.0 featureos:export-anywhere@1.0.1 */
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "node:path";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: [
      { find: "@", replacement: path.resolve(__dirname, "src") },
      // Export anywhere: the Zstandard WebAssembly file for Parquet (the package does not export the path itself)
      {
        find: /^zstd-wasm-file(\?.*)?$/,
        replacement: `${path.resolve(__dirname, "node_modules/@bokuweb/zstd-wasm/dist/web/zstd.wasm").split(path.sep).join("/")}$1`,
      },
    ],
  },
  // The export builders run in a Web Worker that loads ExcelJS, pdf-lib and the Parquet writer on demand
  worker: { format: "es" },
  // Pre-bundle them for the dev server too, so the first export does not make Vite reload the page
  optimizeDeps: {
    include: ["exceljs", "pdf-lib", "@pdf-lib/fontkit", "hyparquet", "hyparquet-writer", "hyparquet-compressors", "fflate", "@bokuweb/zstd-wasm", "pdfjs-dist"],
  },
  server: {
    port: 5173,
    // API_PROXY_TARGET points a second dev server at another backend (for example a test instance on another port).
    proxy: { "/api": { target: process.env.API_PROXY_TARGET || "http://127.0.0.1:8000", changeOrigin: false } },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          react: ["react", "react-dom", "react-router-dom"],
          vendor: ["@tanstack/react-query", "lucide-react", "sonner"],
        },
      },
    },
  },
});
