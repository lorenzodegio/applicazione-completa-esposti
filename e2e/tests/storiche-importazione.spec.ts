/**
 * Importazione in blocco nel browser, contro lo stack vero (worker + finto motore via HTTP).
 * I lotti sono quelli SINTETICI di docs/collaudo/lotti (montati in sola lettura come radice /import); il finto
 * motore risponde con i dati del loro indice per impronta (docs/collaudo/genera_lotti.py). Attesi: lotto1 = 52
 * documenti in 20 pratiche; lotto1 di nuovo = nessun documento nuovo (53 già presenti, copia compresa); lotto2 = 5 documenti, 21 pratiche.
 * Gira dopo percorso-completo.spec.ts (ordine alfabetico), per non rallentarne la coda.
 */
import { expect, test, type Page } from "@playwright/test";

const PASSWORD = "password-sintetica-1";

async function accedi(page: Page, utente: string) {
  await page.goto("/accedi");
  await page.getByLabel("Nome utente").fill(utente);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Accedi" }).click();
  await expect(page.getByRole("navigation", { name: "Menu principale" })).toBeVisible();
}

async function importa(page: Page, cartella: string) {
  await page.getByRole("navigation", { name: "Menu principale" }).getByRole("link", { name: "Importazioni" }).click();
  const modulo = page.getByRole("form", { name: "Nuova importazione" });
  await modulo.getByLabel("Cartella").selectOption(cartella);
  await modulo.getByRole("button", { name: "Avvia importazione" }).click();
  const lotto = page.getByRole("article", { name: `Lotto ${cartella}` }).first();
  await expect(lotto.locator(".tag")).toHaveText("Concluso", { timeout: 200_000 });
  return lotto;
}

const conteggio = (lotto: ReturnType<Page["getByRole"]>, voce: string) =>
  lotto.getByRole("term").filter({ hasText: new RegExp(`^${voce}$`) }).locator("xpath=following-sibling::dd[1]");

async function storiche(page: Page): Promise<number> {
  return (await (await page.request.get("/api/v1/pratiche?storiche=true&per_page=1")).json()).total;
}

test.describe.configure({ mode: "serial" });

test("primo lotto: 52 documenti in 20 pratiche storiche, file saltati e doppioni contati", async ({ browser }) => {
  const admin = await (await browser.newContext()).newPage();
  await accedi(admin, "admin");
  const lotto = await importa(admin, "lotto1");
  await expect(conteggio(lotto, "Importati")).toHaveText("52");
  await expect(conteggio(lotto, "Già presenti")).toHaveText("0");
  await expect(conteggio(lotto, "Doppioni nel lotto")).toHaveText("1");
  await expect(conteggio(lotto, "Saltati per formato")).toHaveText(".eml: 1, .jpg: 2, .txt: 1");
  await expect(lotto).toContainText("52 concluse su 52");
  await expect(lotto).toContainText("pratiche unite 32");
  await expect(lotto).toContainText("proposte da confermare");
  // l'amministratore non vede le pratiche
  expect((await admin.request.get("/api/v1/pratiche?storiche=true")).status()).toBe(403);

  const smi = await (await browser.newContext()).newPage();
  await accedi(smi, "gestore_delle_pratiche");
  expect(await storiche(smi)).toBe(20);
  // né in Smistamento né in Inbox
  for (const elenco of ["smistamento", "inbox"]) {
    const righe = (await (await smi.request.get(`/api/v1/${elenco}?per_page=100`)).json()).items as { storica: boolean }[];
    expect(righe.filter((r) => r.storica)).toEqual([]);
  }
});

test("lo stesso lotto importato di nuovo: nessun documento e nessuna analisi in più", async ({ page }) => {
  await accedi(page, "admin");
  const lotto = await importa(page, "lotto1");
  await expect(conteggio(lotto, "Importati")).toHaveText("0");
  await expect(conteggio(lotto, "Già presenti")).toHaveText("53");     // anche la copia in copie/
  await expect(lotto).toContainText("0 concluse su 0");
  await expect(lotto).toContainText("pratiche unite 0 · nuovi 0");
});

test("il secondo lotto completa le pratiche del primo", async ({ browser }) => {
  const admin = await (await browser.newContext()).newPage();
  await accedi(admin, "admin");
  const lotto = await importa(admin, "lotto2");
  await expect(conteggio(lotto, "Importati")).toHaveText("5");
  await expect(conteggio(lotto, "Già presenti")).toHaveText("1");

  const page = await (await browser.newContext()).newPage();
  await accedi(page, "gestore_delle_pratiche");
  expect(await storiche(page)).toBe(21);
  // filtro «Storiche» in Gestione pratiche, ricerca per protocollo dell'esposto arrivato col secondo lotto
  await page.getByRole("navigation", { name: "Menu principale" }).getByRole("link", { name: "Gestione pratiche" }).click();
  // la casella segue l'indirizzo (filtro nella query): si clicca e si aspetta che risulti spuntata
  const storicheBox = page.getByRole("checkbox", { name: "Storiche" });
  await expect(storicheBox).toBeVisible();
  await storicheBox.click();
  await expect(storicheBox).toBeChecked();
  await expect(page.getByRole("status").filter({ hasText: "pratiche trovate" })).toHaveText("21 pratiche trovate");
  await page.getByLabel("Protocollo, comune o parole").fill("0006120/2024");
  await page.getByRole("button", { name: "Cerca" }).click();
  await expect(page.getByRole("status").filter({ hasText: "trovat" })).toHaveText("1 pratica trovata");
  const riga = page.getByRole("row").filter({ hasText: "0006120/2024" });
  await expect(riga).toContainText("Storica");
  await riga.getByRole("link").click();
  await expect(page.getByText(/Pratica storica, importata dall'archivio/)).toBeVisible();
  // percorso a pallini: esposto (entrata), verbale, riscontro (uscita), ognuno con il suo protocollo
  await page.getByRole("tab", { name: "Percorso" }).click();
  const percorso = page.getByRole("region", { name: "Percorso della pratica" });
  const passi = percorso.locator(".passo");
  await expect(passi.first()).toBeVisible();
  const visti = await passi.evaluateAll((els) => els.map((e) => [
    e.querySelector(".titolo")?.textContent ?? "", e.querySelector(".protocollo")?.textContent ?? "",
    e.classList.contains("concluso") ? "concluso" : e.classList.contains("in_corso") ? "in_corso" : "atteso"]));
  expect(visti).toEqual([
    ["Esposto ricevuto", "Prot. 0006120/2024", "concluso"],
    ["Proposta dell'IA", "", "concluso"],
    ["Verbale di sopralluogo", "Prot. 0006475/2024", "concluso"],
    ["Riscontro ricevuto", "Prot. 0006690/2024", "concluso"],
  ]);
  await page.getByRole("tab", { name: "Documenti" }).click();
  await expect(page.getByRole("region", { name: "Documenti" }).locator(".voce")).toHaveCount(3);
});

test("una proposta «stesso luogo» non unisce nulla finché lo smistatore non la conferma", async ({ page }) => {
  await accedi(page, "gestore_delle_pratiche");
  const r = await (await page.request.get("/api/v1/pratiche?storiche=true&testo=0001777%2F2024")).json();
  expect(r.total).toBe(1);
  await page.goto(`/pratiche/${r.items[0].id}?scheda=collegamenti`);
  const sezione = page.getByRole("region", { name: "Collegamenti" });
  const proposta = sezione.locator(".voce").filter({ hasText: "Stesso luogo (proposta da confermare)" });
  await expect(proposta).toHaveCount(1);
  await expect(proposta).toContainText("non unisce nulla finché qualcuno non lo conferma");
  await proposta.getByRole("button", { name: "Conferma" }).click();
  await expect(sezione.locator(".voce").filter({ hasText: "proposta da confermare" })).toHaveCount(0);
  expect(await storiche(page)).toBe(20);                           // le due pratiche sono diventate una
  await page.getByRole("tab", { name: "Documenti" }).click();
  await expect(page.getByRole("region", { name: "Documenti" }).locator(".voce")).toHaveCount(4);
});
