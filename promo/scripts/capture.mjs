// Captures the app screens used by the promo video (2x desktop, 3x phone, JPEG).
// Start the app on the demo data first (see promo/README.md), then:
//   node promo/scripts/capture.mjs [base URL] [output folder]
// Requires Playwright with a Chromium build (`npx playwright install chromium` if missing).
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";

// require() so a globally installed Playwright is found too (NODE_PATH).
const { chromium } = createRequire(import.meta.url)("playwright");

const BASE = process.argv[2] ?? "http://127.0.0.1:8000";
const OUT = process.argv[3] ?? "promo/video/public/shots";
const YEAR = new Date().getFullYear();
const LAST = String(new Date().getMonth() || 12).padStart(2, "0");
mkdirSync(OUT, { recursive: true });

const desktop = [
  ["/", "dashboard-late"],
  ["/properties/1", "property"],
  [`/properties/1/tenants/1/receipts/${LAST === "12" ? YEAR - 1 : YEAR}-${LAST}`, "receipt"],
  [`/finances/tax?year=${YEAR}`, "tax"],
  ["/properties/3/finances", "cashflow"],
  ["/properties/3/applications/1/schedule", "loan"],
  ["/entities", "sci"],
  ["/properties/2/diagnostics", "diagnostics"],
  ["/properties/3/maintenance", "maintenance"],
  ["/properties/1/claims", "claims"],
  ["/properties/1/documents", "documents"],
  ["/search?query=chauffe-eau", "search"],
  ["/agenda", "agenda"],
  ["/contacts/1", "contact"],
  ["/properties/1/candidates", "candidates"],
  ["/properties/2/contracts", "contracts"],
  ["/properties/4", "parking"],
  ["/properties/1/tenants/1/lease", "lease-form"],
  ["/properties/1/inspections/1", "inspection"],
];
const phone = [
  ["/", "m-dashboard-late"],
  ["/properties/1/finances", "m-finances"],
  ["/properties/1", "m-property"],
];

const browser = await chromium.launch();

async function shoot(viewport, scale, pages) {
  const context = await browser.newContext({ viewport, deviceScaleFactor: scale, reducedMotion: "reduce", locale: "fr-FR" });
  await context.addCookies([{ name: "current_user_id", value: "1", url: BASE }]);
  const page = await context.newPage();
  await page.goto(BASE + "/");
  await page.waitForTimeout(800); // the service worker reloads the first page once
  for (const [path, name] of pages) {
    await page.goto(BASE + path);
    await page.waitForTimeout(500);
    await page.addStyleTag({ content: ".pwa-toast,.toast-box{display:none!important}" });
    // Payments of each contract, unfolded for the shot.
    await page.evaluate(() => document.querySelectorAll(".contract-payments").forEach((d) => (d.open = true)));
    // The lease form as a landlord fills it: a few suggestions ticked (not saved).
    if (name === "lease-form") {
      await page.evaluate((ticks) => {
        for (const label of document.querySelectorAll("#lease-form label.pick")) {
          if (ticks.includes(label.textContent.trim())) label.querySelector("input").checked = true;
        }
      }, ["électrique", "ballon électrique", "cave", "local vélos privatif", "ascenseur", "interphone", "digicode",
          "local vélos", "local poubelles", "fibre optique", "D", "française", "salarié(e)", "célibataire",
          "de 1975 à 1989", "1 000", "2"]);
    }
    await page.screenshot({ path: `${OUT}/${name}.jpg`, fullPage: true, type: "jpeg", quality: 86 });
  }
  await context.close();
}

// The tenant portal lives behind a secret link: create one, then capture it like a tenant would.
{
  const context = await browser.newContext();
  await context.addCookies([{ name: "current_user_id", value: "1", url: BASE }]);
  const html = await (await context.request.post(`${BASE}/properties/1/tenants/1/portal`)).text();
  const link = html.match(/\/locataire\/[A-Za-z0-9_-]+/)[0];
  desktop.push([link, "portal"]);
  await context.close();
}

await shoot({ width: 1440, height: 900 }, 2, desktop);

// The rent revision letter (PDF) as an image 2880 px wide, like a 1440 px page at 2x: needs
// pdftoppm (poppler-utils).
{
  const context = await browser.newContext();
  await context.addCookies([{ name: "current_user_id", value: "1", url: BASE }]);
  const pdf = await (await context.request.get(`${BASE}/properties/1/tenants/1/revisions/1/letter.pdf`)).body();
  writeFileSync(`${OUT}/revision-letter.pdf`, pdf);
  execFileSync("pdftoppm", ["-r", "348", "-jpeg", "-jpegopt", "quality=86", "-singlefile",
    `${OUT}/revision-letter.pdf`, `${OUT}/revision-letter`]);
  execFileSync("rm", [`${OUT}/revision-letter.pdf`]);
  await context.close();
}
// The inventory gallery opened on an item: suggested photos first, one of them ticked.
{
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2, reducedMotion: "reduce" });
  await context.addCookies([{ name: "current_user_id", value: "1", url: BASE }]);
  const page = await context.newPage();
  await page.goto(BASE + "/properties/1/inventory");
  await page.waitForTimeout(800);
  await page.goto(BASE + "/properties/1/inventory");
  await page.addStyleTag({ content: ".pwa-toast,.toast-box{display:none!important}" });
  await page.locator("tr:has(input[value='Canapé 3 places']) .inventory-gallery-button").click();
  await page.waitForSelector("#inventory-photo-dialog[open]");
  await page.locator(".photo-dialog-suggested .photo-tile").first().click();
  await page.waitForTimeout(400);
  await page.screenshot({ path: `${OUT}/inventory-photos.jpg`, type: "jpeg", quality: 86 });

  // The draft lease: its last page, « À prévoir pour la signature », highlighted.
  await page.goto(BASE + "/properties/1/tenants/1/lease");
  const bytes = await page.evaluate(async () => {
    const form = document.querySelector("#lease-form");
    const data = new FormData(form);
    data.set("action", "draft");
    const response = await fetch(form.getAttribute("action") || location.pathname, { method: "POST", body: data });
    return Array.from(new Uint8Array(await response.arrayBuffer()));
  });
  writeFileSync(`${OUT}/lease-draft.pdf`, Buffer.from(bytes));
  const pages = execFileSync("pdfinfo", [`${OUT}/lease-draft.pdf`]).toString().match(/Pages:\s+(\d+)/)[1];
  execFileSync("pdftoppm", ["-r", "348", "-jpeg", "-jpegopt", "quality=86", "-singlefile", "-f", pages, "-l", pages,
    `${OUT}/lease-draft.pdf`, `${OUT}/lease-signing`]);
  execFileSync("rm", [`${OUT}/lease-draft.pdf`]);
  await context.close();
}
await shoot({ width: 390, height: 844 }, 3, phone);

// Pay the overdue rent through the app, then capture the "after" state.
const context = await browser.newContext();
await context.addCookies([{ name: "current_user_id", value: "1", url: BASE }]);
const response = await context.request.post(`${BASE}/properties/2/tenants/2/rent/${LAST === "12" ? YEAR - 1 : YEAR}-${LAST}`, {
  form: { is_paid: "1" }, maxRedirects: 0,
});
console.log("rent paid:", response.status());
await context.close();
await shoot({ width: 1440, height: 900 }, 2, [["/", "dashboard-paid"]]);
await shoot({ width: 390, height: 844 }, 3, [["/", "m-dashboard"]]);

await browser.close();
console.log(`Screens saved in ${OUT}`);
