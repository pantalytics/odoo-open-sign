// The sender: somebody with Sign in their own Odoo, on its screens.
const {Odoo, Report, URL_BASE, check, chromium, download, link, makePdf, person, send, signByHttp} = require("./lib.cjs");

(async () => {
    const report = new Report();
    const odoo = await new Odoo("admin").connect();
    const browser = await chromium.launch();
    const session = await browser.newContext({viewport: {width: 1440, height: 1000}});
    const page = await session.newPage();
    let crashes = [];
    page.on("pageerror", (error) => crashes.push(String(error)));
    await page.goto(`${URL_BASE}/web/login`);
    await page.fill("#login", "admin");
    await page.fill("#password", "admin");
    await page.click("button[type=submit]");
    await page.locator(".o_navbar").waitFor({timeout: 60000});

    const [{id: action}] = await odoo.search("ir.actions.act_window", [["res_model", "=", "pan.sign.send"]], ["id"]);
    const modal = page.locator(".modal:not(.o_inactive_modal)");
    const requests = (name) => odoo.search("sign.oca.request", [["name", "=", name]], ["state", "signer_ids", "pan_in_order"]);
    const settled = () => page.waitForLoadState("networkidle", {timeout: 1500}).catch(() => {}).then(() => page.waitForTimeout(300));
    async function wizard(name, file, signers) {
        await page.goto(`${URL_BASE}/odoo/action-${action}`);
        await modal.waitFor();
        await modal.locator("[name=upload] input[type=file]").setInputFiles({name: `${name}.pdf`, mimeType: "application/pdf", buffer: file});
        for (const signer of signers) await addSigner(signer);
    }
    async function addSigner(signer) {
        await modal.getByText("Add a line").click();
        const input = modal.locator(".o_selected_row [name=partner_id] input");
        await input.fill(signer.email);
        await page.locator(".o-autocomplete--dropdown-item", {hasText: signer.name}).first().click();
        await settled();
    }
    async function order(customer, price = 100) {
        const [product] = await odoo.search("product.product", [["sale_ok", "=", true]], ["id"], {limit: 1});
        const id = await odoo.create("sale.order", {partner_id: customer.id, order_line: [[0, 0, {product_id: product.id, price_unit: price}]]});
        const [line] = await odoo.search("sale.order.line", [["order_id", "=", id]], ["id"]);
        return {id, line: line.id, name: (await odoo.read("sale.order", id, ["name"])).name};
    }
    const openOrder = async (quote) => {
        await page.goto(`${URL_BASE}/odoo/sales/${quote.id}`);
        await page.locator(".o_form_view").waitFor();
        await settled();
    };
    const banner = page.getByText("This quotation changed after it was sent for signature.");

    await report.scenario("B01", "Send a document: upload, pick the signer, Send; a double click sends once", async () => {
        const name = `Lease ${Date.now()}`;
        const ann = await person(odoo, `Ann ${Date.now()}`);
        await wizard(name, makePdf([{}]), [ann]);
        check((await modal.locator("[name=name] input").inputValue()) === name, "the name of the file is not filled in");
        check(!(await modal.locator("[name=in_order]").count()), "an order is asked for one signer");
        await modal.getByRole("button", {name: "Send", exact: true}).dblclick();
        await settled();
        await page.waitForTimeout(1000);
        const made = await requests(name);
        check(made.length === 1, `${made.length} requests`);
        check(made[0].state === "0_sent", made[0].state);
        check(await link(odoo, ann), "no mail");
        check(await page.locator(".o_form_view").getByText(ann.name).first().isVisible(), "the request does not open");
    });
    await report.scenario("B02", "Signing order: offered with two signers, and shown on the request", async () => {
        const name = `Order ${Date.now()}`;
        const people = [await person(odoo, `Ann ${Date.now()}`), await person(odoo, `Bob ${Date.now()}`)];
        await wizard(name, makePdf([{}]), people);
        await modal.locator("[name=in_order] input").check();
        await modal.getByRole("button", {name: "Send", exact: true}).click();
        await page.locator(".o_form_view [name=pan_in_order]").waitFor({timeout: 15000});
        const [made] = await requests(name);
        check(made.pan_in_order, "sent to everyone at once");
        check(!(await link(odoo, people[1])), "the second has a mail already");
    });
    for (const [id, title, file, said] of [
        ["B03", "a file with one space", Buffer.from(" "), "not a PDF"],
        ["B04", "a picture called .pdf", Buffer.from("\x89PNG nothing"), "not a PDF"],
        ["B05", "a PDF cut in half", makePdf([{}]).subarray(0, 300), "damaged"],
    ]) {
        await report.scenario(id, `Send ${title}: told in the window, which stays open`, async () => {
            const name = `Bad ${Date.now()}`;
            await wizard(name, file, [await person(odoo, `Ann ${Date.now()}`)]);
            await modal.getByRole("button", {name: "Send", exact: true}).click();
            await page.locator(".modal", {hasText: said}).waitFor({timeout: 10000});
            check(!(await requests(name)).length, "a request was made");
            await page.locator(".modal", {hasText: said}).locator(".modal-footer button").first().click();
            await modal.locator("[name=signer_ids]").waitFor({timeout: 5000});
        });
    }
    await report.scenario("B06", "Quotation: sent, price changed: a warning, and Send again cancels the first", async () => {
        const customer = await person(odoo, `Customer ${Date.now()}`);
        const quote = await order(customer);
        await openOrder(quote);
        await page.getByRole("button", {name: "Send for signature"}).click();
        await modal.locator("[name=signer_ids]").waitFor();
        check(!(await modal.locator("[name=cancel_open]").count()), "asks about an earlier request that is not there");
        await modal.getByRole("button", {name: "Send", exact: true}).click();
        await modal.waitFor({state: "detached", timeout: 30000});
        const first = await link(odoo, customer);
        check(first, "no mail");
        await openOrder(quote);
        check(!(await banner.isVisible()), "warns while nothing changed");
        await odoo.call("sale.order.line", "write", [[quote.line], {price_unit: 250}]);
        await openOrder(quote);
        check(await banner.isVisible(), "no warning");
        const said = await fetch(first).then((r) => r.text());
        check(said.includes("This quotation changed. Ask for a new one."), "the link does not say that it changed");
        await page.getByRole("button", {name: "Send again"}).click();
        await modal.locator("[name=cancel_open] input").waitFor();
        check(await modal.locator("[name=cancel_open] input").isChecked(), "the earlier request would stay open");
        await modal.getByRole("button", {name: "Send", exact: true}).click();
        await modal.waitFor({state: "detached", timeout: 30000});
        const second = await link(odoo, customer);
        check(second !== first, "no second mail");
        const old = await fetch(first).then((r) => r.text());
        check(old.includes("can no longer be signed"), "the first link still signs");
        await openOrder(quote);
        check(!(await banner.isVisible()), "still warns after sending again");
    });
    await report.scenario("B07", "Quotation cancelled: the customer cannot sign it any more", async () => {
        const customer = await person(odoo, `Customer ${Date.now()}`);
        const quote = await order(customer);
        await send(odoo, [customer], {record: ["sale.order", quote.id]});
        const url = await link(odoo, customer);
        await odoo.call("sale.order", "action_cancel", [[quote.id]]);
        check((await fetch(url).then((r) => r.text())).includes("can no longer be signed"), "the link still signs");
    });
    await report.scenario("B08", "Quotation signed: the PDF is in its chatter", async () => {
        const customer = await person(odoo, `Customer ${Date.now()}`);
        const quote = await order(customer);
        await send(odoo, [customer], {record: ["sale.order", quote.id]});
        await signByHttp(await link(odoo, customer));
        await openOrder(quote);
        await page.locator(".o-mail-Message", {hasText: "is signed by everyone"}).first().waitFor({timeout: 15000});
        check(await page.locator(".o-mail-AttachmentContainer", {hasText: "(signed).pdf"}).first().count(), "no signed PDF");
    });
    await report.scenario("B13", "Quotation signed, changed and confirmed: a note says the document is of an earlier version", async () => {
        const customer = await person(odoo, `Customer ${Date.now()}`);
        const quote = await order(customer);
        await odoo.call("sale.order.line", "write", [[quote.line], {tax_ids: [[5]]}]);
        await send(odoo, [customer], {record: ["sale.order", quote.id], source: "report"});
        await signByHttp(await link(odoo, customer));
        await odoo.call("sale.order.line", "write", [[quote.line], {price_unit: 150}]);
        await openOrder(quote);
        await page.locator("button[name=action_confirm]:visible").first().click();
        await page.locator(".o-mail-Message", {hasText: "Confirmed at 150.00. The signed document is of an earlier version."}).waitFor({timeout: 15000});
        check((await odoo.read("sale.order", quote.id, ["state"])).state === "sale", "not confirmed");
    });
    await report.scenario("B14", "Quotation sent, a letter typed in the terms and taken out again: it can still be signed", async () => {
        const customer = await person(odoo, `Customer ${Date.now()}`);
        for (const note of ["<h1>Terms</h1><p>Net 30</p>", false]) {
            const quote = await order(customer);
            await odoo.call("sale.order", "write", [[quote.id], {note}]);
            const {note: before} = await odoo.read("sale.order", quote.id, ["note"]);
            const request = await send(odoo, [customer], {record: ["sale.order", quote.id], source: "report"});
            await openOrder(quote);
            const terms = page.locator("[name=note] .odoo-editor-editable");
            await terms.click();
            await page.keyboard.type("x");
            await page.keyboard.press("Backspace");
            await page.locator(".o_form_button_save").click();
            await settled();
            const {note: after} = await odoo.read("sale.order", quote.id, ["note"]);
            check(after !== before, "the editor left no mark, so this shows nothing");
            await openOrder(quote);
            check(!(await banner.isVisible()), `warns: ${before} became ${after}`);
            await signByHttp(await link(odoo, customer));
            check((await odoo.read("sign.oca.request", request, ["state"])).state === "2_signed", "not signed");
        }
    });
    await report.scenario("B09", "Place the fields by hand: right click, pick, drag, Send", async () => {
        const ann = await person(odoo, `Ann ${Date.now()}`);
        const id = await send(odoo, [ann], {placement: "manual"});
        const [{id: list}] = await odoo.search("ir.actions.act_window", [["res_model", "=", "sign.oca.request"], ["view_mode", "like", "form"]], ["id"], {limit: 1});
        await page.goto(`${URL_BASE}/odoo/action-${list}/${id}`);
        await page.getByRole("button", {name: "Place Fields"}).click();
        const frame = page.frameLocator("iframe.o_sign_oca_iframe");
        await frame.locator(".o_sign_oca_ready").waitFor({state: "attached", timeout: 30000});
        const sheet = frame.locator(".page").first();
        await sheet.click({button: "right", position: {x: 200, y: 200}});
        await frame.getByText("Signature", {exact: true}).click();
        const field = frame.locator(".o_sign_oca_field");
        await field.waitFor();
        const grip = await field.locator(".o_sign_oca_draggable").boundingBox();
        await page.mouse.move(grip.x + 3, grip.y + 3);
        await page.mouse.down();
        await page.mouse.move(grip.x + 100, grip.y + 80, {steps: 5});
        await page.mouse.up();
        await settled();
        const {signatory_data: data} = await odoo.read("sign.oca.request", id, ["signatory_data"]);
        const [item] = Object.values(data);
        const box = await sheet.boundingBox();
        const left = ((await field.boundingBox()).x - box.x) / box.width * 100;
        check(Math.abs(item.position_x - left) < 1, `kept at ${item.position_x}, shown at ${left}`);
        await page.goto(`${URL_BASE}/odoo/action-${list}/${id}`);
        await page.locator("button[name=action_send]").click();
        await settled();
        check((await odoo.read("sign.oca.request", id, ["state"])).state === "0_sent", "not sent");
        await signByHttp(await link(odoo, ann));
        await download(await link(odoo, ann));
    });
    await report.scenario("B10", "New address and a reminder: a new link, and the old one says where to look", async () => {
        const ann = await person(odoo, `Ann ${Date.now()}`);
        const id = await send(odoo, [ann]);
        const first = await link(odoo, ann);
        await odoo.call("res.partner", "write", [[ann.id], {email: `new.${ann.email}`}]);
        await odoo.call("sign.oca.request", "action_pan_remind", [[id]]);
        const second = await link(odoo, ann);
        check(first !== second, "the link went on to work for the old address");
        check((await fetch(first).then((r) => r.text())).includes("last mail"), "the old link says nothing");
        await signByHttp(second);
    });
    await report.scenario("B11", "Template changed, archived and deleted after sending: the request stays as it was sent", async () => {
        const ann = await person(odoo, `Ann ${Date.now()}`);
        const [role] = await odoo.search("sign.oca.role", [], ["id"], {limit: 1});
        const [field] = await odoo.search("sign.oca.field", [["field_type", "=", "signature"]], ["id"], {limit: 1});
        const template = await odoo.create("sign.oca.template", {
            name: `Template ${Date.now()}`,
            data: makePdf([{}]).toString("base64"),
            item_ids: [[0, 0, {role_id: role.id, field_id: field.id, page: 1, position_x: 10, position_y: 10, width: 20, height: 5}]],
        });
        const context = {default_template_id: template};
        const make = async () => {
            const [w] = await odoo.call("sign.oca.template.generate", "create", [[{template_id: template, signer_ids: [[5], [0, 0, {role_id: role.id, partner_id: ann.id}]]}]], {context});
            await odoo.call("sign.oca.template.generate", "generate", [[w]], {context});
        };
        await make();
        await odoo.call("sign.oca.template", "write", [[template], {data: makePdf([{}, {}, {}]).toString("base64"), active: false}]);
        await odoo.call("sign.oca.template", "unlink", [[template]]);
        const url = await link(odoo, ann);
        await signByHttp(url);
        const {render} = require("./lib.cjs");
        check(render(await download(url), 20).length === 2, "another document than the one that was sent");
    });
    await report.scenario("B12", "No script errors on any of these screens", async () => {
        check(!crashes.length, crashes.slice(0, 3).join(" | "));
    });
    await browser.close();
    report.end();
})().catch((error) => {
    console.log("FAIL", error);
    process.exit(1);
});
