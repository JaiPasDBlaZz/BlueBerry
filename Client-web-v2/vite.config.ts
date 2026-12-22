import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Fixed port: the origin http://localhost:5173 is the one to add to the add-on's
// “Allowed web origins” preference. From another origin, the bridge replies 403.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true },
});
