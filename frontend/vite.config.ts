/* featureos:sign-in-code@1.0.0 featureos:export-anywhere@1.0.1 featureos:scheduled-reports-module@1.0.10 */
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
    // Scheduled reports (part 154): a report e-mail's link opens http://localhost:5173/r/... . Node resolves "localhost"
    // to [::1] alone, which refuses IPv4 clients; 127.0.0.1 answers them, and browsers fall back to it from [::1].
    // Loopback only: the dev server is not opened to the network.
    host: "127.0.0.1",
    // API_PROXY_TARGET points a second dev server at another backend (for example a test instance on another port).
    // "/r/": the shared report page and its stop page (scheduled reports), served by the API as plain HTML.
    proxy: {
      "/api": { target: process.env.API_PROXY_TARGET || "http://127.0.0.1:8000", changeOrigin: false },
      "/r/": { target: process.env.API_PROXY_TARGET || "http://127.0.0.1:8000", changeOrigin: false },
    },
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
