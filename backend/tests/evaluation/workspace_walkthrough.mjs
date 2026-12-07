import assert from "node:assert/strict";
import {readFile,writeFile} from "node:fs/promises";
import path from "node:path";
import {createRequire} from "node:module";

const [driver, origin, doc, signal] = process.argv.slice(2);
const moduleRoot = driver.endsWith("package.json") ? path.dirname(driver) : driver;
const {chromium} = createRequire(import.meta.url)(moduleRoot);
const browser = await chromium.launch({channel:"chrome",headless:true,
  args:["--disable-background-networking","--no-first-run","--disable-sync"]});
try {
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", err => errors.push(err.message));
  await page.route("**/*", route => new URL(route.request().url()).origin === origin
    ? route.continue() : route.abort());
  // Keep the production loopback socket contract and route it to this isolated instance.
  await page.addInitScript(port => {
    const Native = window.WebSocket;
    window.WebSocket = class extends Native {
      constructor(address, protocols) {
        const url = new URL(address);
        if (url.hostname !== "127.0.0.1") throw Error("Unexpected remote socket");
        url.port = port;
        super(url,protocols);
      }
    };
  }, new URL(origin).port);
  await page.goto(origin);
  await page.locator("#trace-toggle").click();
  await page.locator("#bookmarks summary").click();
  await page.locator("#bookmark-name").fill("Ready for review");
  await page.locator("#bookmark-next").fill("Review the meeting notes");
  await page.locator("#bookmark-resources").fill(doc+"\napp:Fixture viewer");
  await page.locator("#bookmark-form button").first().click();
  const option = page.locator("#bookmark-list option").filter({hasText:"Ready for review"});
  await option.waitFor({state:"attached"});
  const id = await option.getAttribute("value");
  await page.locator("#task-title").fill("Other task");
  await page.locator("#workspace button").click();
  await page.waitForFunction(() => document.querySelector("#active-task").value!=="desktop");
  await page.locator("#bookmark-list").selectOption(id);
  await page.locator("#resume-bookmark").click();
  await page.getByRole("button",{name:"Open 2",exact:true}).click();
  await page.waitForFunction(() => document.querySelector("#transcript").textContent.includes("Open request sent"));
  let nativeText;
  for (let i=0;i<80;i++) {
    try {nativeText = await readFile(signal,"utf8"); break;} catch {await new Promise(r=>setTimeout(r,100));}
  }
  assert.equal(nativeText,"Synthetic work sample.");
  await writeFile(doc,"Changed fixture");
  await page.reload();
  if (!await page.locator("#trace").isVisible()) await page.locator("#trace-toggle").click();
  if (!await page.locator("#bookmarks").evaluate(el => el.open)) await page.locator("#bookmarks summary").click();
  await page.locator("#bookmark-list").selectOption(id);
  await page.locator("#resume-bookmark").click();
  await page.locator("#cards article").filter({hasText:"Changed since capture"}).waitFor();
  assert.equal(await page.getByRole("button",{name:"Open 1",exact:true}).count(),0);
  assert.equal(await page.locator("#active-task").inputValue(),"desktop");
  await page.locator("#delete-bookmark").click();
  await page.getByRole("button",{name:"Confirm delete",exact:true}).click();
  await option.waitFor({state:"detached"});
  assert.equal(await page.locator("#cards article").count(),0);
  await page.locator("#task-work summary").click();
  const action = page.locator("#work-action"), input = page.locator("#work-text");
  const submit = page.locator("#work-submit");
  await input.fill(doc+"\n"+signal);
  await submit.click();
  await page.getByText("Selected 2 files for this task.",{exact:true}).waitFor();
  for (const name of ["compare","checklist","pack"]) {
    await action.selectOption(name);
    if (name==="checklist") await input.fill("Synthetic work sample.");
    await submit.click();
    if (name==="pack") await page.getByRole("button",{name:"Create verified pack",exact:true}).click();
    const save = page.getByRole("button",{name:name==="pack"?"Save pack routine":"Save routine",exact:true});
    await save.click();
    await page.locator("#transcript").filter({hasText:"Saved "+name+" routine"}).waitFor();
    await action.selectOption("routine");
    await page.locator("#work-routine").selectOption(name);
    await submit.click();
    const run = page.getByRole("button",{name:name==="pack"?"Create verified pack":"Run on these files",exact:true});
    await run.click();
    const close=page.locator("#cards article").filter({hasText:name==="pack"?"Document pack receipt":"Document "+name});
    await close.getByRole("button",{name:"Cancel",exact:true}).click();
  }
  await action.selectOption("history"); await submit.click();
  await page.locator("#cards article").filter({hasText:"Document receipts"}).filter({hasText:"verified"}).waitFor();
  assert.deepEqual(errors,[]);
  console.log("PASS: capture, cross-task resume, native fixture viewer, reconnect, changed file, deletion, three saved and rehearsed document routines, and verified pack receipts.");
} finally {await browser.close();}
