// Check the licences of the web app's production dependencies.
//
// Usage, from apps/web:
//   pnpm licenses list --prod --json | node ../../tools/ci/check-web-licenses.mjs
//
// A package passes when its licence is permissive, or when it is listed in REVIEWED with the
// licence recorded there (see THIRD_PARTY_NOTICES.md). Anything else fails the check.

const PERMISSIVE = new Set([
  "0BSD",
  "Apache-2.0",
  "BSD-2-Clause",
  "BSD-3-Clause",
  "ISC",
  "MIT",
  // Fonts bundled with the app; the OFL allows bundling with software.
  "OFL-1.1",
  // Browser support data used at build time; attribution only.
  "CC-BY-4.0",
]);

// Packages under a copyleft licence, reviewed and used unmodified.
const REVIEWED = new Map([
  ["@img/sharp-libvips-linux-x64", "LGPL-3.0-or-later"],
  ["@img/sharp-libvips-linuxmusl-x64", "LGPL-3.0-or-later"],
  ["@img/sharp-libvips-linux-arm64", "LGPL-3.0-or-later"],
  ["@img/sharp-libvips-linuxmusl-arm64", "LGPL-3.0-or-later"],
  ["@img/sharp-libvips-darwin-arm64", "LGPL-3.0-or-later"],
  ["@img/sharp-libvips-darwin-x64", "LGPL-3.0-or-later"],
  ["elkjs", "EPL-2.0 OR GPL-3.0-or-later"],
  // Dual licensed; used under Apache-2.0. Monaco's hover text sanitiser.
  ["dompurify", "(MPL-2.0 OR Apache-2.0)"],
  // GSAP's no-charge standard licence: free use in any project, unmodified. Interface motion.
  ["gsap", "Standard 'no charge' license: https://gsap.com/standard-license."],
]);

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const byLicence = JSON.parse(Buffer.concat(chunks).toString("utf8"));

let count = 0;
const problems = [];
for (const [licence, packages] of Object.entries(byLicence)) {
  for (const pkg of packages) {
    count += 1;
    if (PERMISSIVE.has(licence)) continue;
    if (REVIEWED.get(pkg.name) === licence) continue;
    problems.push(`${pkg.name}: ${licence} needs review`);
  }
}
for (const line of problems) console.error(line);
console.log(`${count} packages checked, ${problems.length} problems`);
process.exit(problems.length > 0 ? 1 : 0);
