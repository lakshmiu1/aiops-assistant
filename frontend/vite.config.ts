import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      // WebSocket proxy
      "/ws": {
        target: "ws://localhost:8000",
        ws: true,
        rewriteWsOrigin: true,
      },
      // HTTP API proxy
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
