import { copyFile } from "node:fs/promises";
import { build } from "esbuild";

await Promise.all([
  build({
    entryPoints: ["src/main.ts", "src/preload.ts", "src/avatar-preload.ts"],
    outdir: "dist",
    outExtension: { ".js": ".cjs" },
    bundle: true,
    platform: "node",
    external: ["electron"],
  }),
  build({
    entryPoints: { renderer: "src/renderer.tsx", avatar: "src/renderer/avatar/avatar.ts" },
    outdir: "dist",
    bundle: true,
    define: { "process.env.NODE_ENV": '"production"' },
  }),
]);
await copyFile("src/index.html", "dist/index.html");
await copyFile("src/styles.css", "dist/styles.css");
await copyFile("src/renderer/settings/theme.css", "dist/settings-theme.css");
await copyFile("src/hotkey.py", "dist/hotkey.py");
await copyFile("src/pcm-worklet.js", "dist/pcm-worklet.js");
for (const file of ["avatar.html", "avatar.css"]) {
  await copyFile(`src/renderer/avatar/${file}`, `dist/${file}`);
}
