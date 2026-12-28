// What goes with sending: several documents, later, in person, somebody else, many at once.
// SHOTS=/some/folder keeps a picture of each screen, on a desk and on a phone.
const path = require("path");
const {Odoo, Report, URL_BASE, check, chromium, download, fillSignature, link, makePdf, open, person, send, signByHttp, signFrame} = require("./lib.cjs");

(async () => {
    const report = new Report();
    const odoo = await new Odoo("admin").connect();
    const browser = await chromium.launch();
    const crashes = [];
    const watch = (page) => page.on("pageerror", (error) => crashes.push(String(error)));
    async function shot(page, name) {
        if (process.env.SHOTS) await page.screenshot({path: path.join(process.env.SHOTS, `sending-${name}.png`)});
    }
    async function session(width) {
        const context = await browser.newContext({viewport: {width, height: width < 500 ? 844 : 1000}, hasTouch: width < 500});
        const page = await context.newPage();
        watch(page);
        await page.goto(`${URL_BASE}/web/login`);
        await page.fill("#login", "admin");
        await page.fill("#password", "admin");
        await page.click("button[type=submit]");
        await page.locator(".o_navbar").waitFor({timeout: 60000});
        return page;
    }
    const settled = (page) => page.waitForLoadState("networkidle", {timeout: 2000}).catch(() => {}).then(() => page.waitForTimeout(400));
    const modalOf = (page) => page.locator(".modal:not(.o_inactive_modal)");
    const fits = async (page, name) => {
        const [wide, room] = await page.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth]);
        check(wide <= room + 1, `${name} is ${wide} wide on ${room}`);
    };
    const request = (id, fields) => odoo.read("sign.oca.request", id, fields);
    async function openRequest(page, id) {
        await page.goto(`${URL_BASE}/odoo/sign.oca.request/${id}`);
        await page.locator(".o_form_view").waitFor();
        await settled(page);
    }
    /** Buttons of a form are in a menu when there is no room. */
    async function press(page, method) {
        const button = page.locator(`.o_form_view button[name=${method}]:visible, .o-dropdown--menu button[name=${method}]:visible`).first();
        await page.locator(".o_form_statusbar").waitFor();
        await settled(page);
        if (!(await button.isVisible())) {
            await page.locator(".o_form_statusbar .o_statusbar_buttons button:has(.oi-ellipsis-v, .fa-ellipsis-v)").click();
            await settled(page);
        }
        await button.click();
    }
    /** Pick a contact: from the list below the field, or on a phone in a window. */
    async function pick(page, field, who) {
        const windows = await page.locator(".modal").count();
        await field.click();
        await settled(page);
        if ((await page.locator(".modal").count()) > windows) {
            const list = page.locator(".modal").last();
            await list.locator(".o_kanban_record, .o_data_row").first().waitFor();
            await settled(page);
            const search = list.locator(".o_searchview_input");
            if (!(await search.isVisible())) await list.locator(".o_control_panel button:has(.oi-search), .o_control_panel button:has(.fa-search)").first().click();
            await search.pressSequentially(who.name);
            await page.keyboard.press("Enter");
            await settled(page);
            await list.locator(".o_kanban_record, .o_data_row", {hasText: who.name}).first().click();
        } else {
            await field.fill(who.name);
            await page.locator(".o-autocomplete--dropdown-item", {hasText: who.name}).first().click();
        }
        await settled(page);
    }
    async function template(name, roles = 1) {
        const field = (await odoo.search("sign.oca.field", [["field_type", "=", "signature"]], ["id"], {limit: 1}))[0].id;
        const all = await odoo.search("sign.oca.role", [["name", "like", "Signer"]], ["id"], {limit: roles, order: "id"});
        return odoo.create("sign.oca.template", {
            name,
            data: makePdf([{}]).toString("base64"),
            item_ids: all.map((role, i) => [0, 0, {field_id: field, role_id: role.id, position_x: 10, position_y: 10 + 20 * i, width: 25, height: 6}]),
        });
    }

    for (const width of [1440, 390]) {
        const where = width < 500 ? "phone" : "desk";
        const page = await session(width);
        const modal = modalOf(page);
        const [{id: action}] = await odoo.search("ir.actions.act_window", [["res_model", "=", "pan.sign.send"]], ["id"]);

        await report.scenario("E01", `Three PDFs in one request, on a ${where}: the signer jumps, and downloads each`, async () => {
            const ann = await person(odoo, `Ann ${Date.now()}`);
            await page.goto(`${URL_BASE}/odoo/action-${action}`);
            await modal.waitFor();
            await modal.locator("[name=upload] input[type=file]").setInputFiles({name: "Lease.pdf", mimeType: "application/pdf", buffer: makePdf([{}, {}])});
            await modal.locator("[name=document_ids] input[type=file]").setInputFiles([
                {name: "House rules.pdf", mimeType: "application/pdf", buffer: makePdf([{}])},
                {name: "Prices.pdf", mimeType: "application/pdf", buffer: makePdf([{}])},
            ]);
            await settled(page);
            await modal.locator("[name=signer_ids]").getByText(/Add a line|Add/).first().click();
            await pick(page, modal.locator(".o_selected_row [name=partner_id] input"), ann);
            await settled(page);
            await shot(page, `window-${width}`);
            await modal.locator(".modal-body").evaluate((el) => el.scrollTo(0, el.scrollHeight));
            await shot(page, `window-below-${width}`);
            await modal.getByRole("button", {name: "Send", exact: true}).click();
            await modal.waitFor({state: "detached", timeout: 30000});
            await settled(page);
            await shot(page, `request-${width}`);
            const url = await link(odoo, ann);
            const visitor = await browser.newContext({viewport: {width, height: 844}, hasTouch: width < 500});
            const signer = await visitor.newPage();
            watch(signer);
            await open(signer, url);
            const bar = signer.locator(".o_pan_sign_documents button");
            check((await bar.count()) === 4, `${await bar.count()} documents`);
            await fits(signer, "the page of the signer");
            await bar.nth(2).click();
            await signer.waitForTimeout(800);
            const at = await signer.locator("iframe").first().evaluate((f) => f.contentWindow.PDFViewerApplication.page);
            check(at === 4, `Prices is on page 4, this is ${at}`);
            await shot(signer, `signer-${width}`);
            await fillSignature(signer);
            await signer.locator("#sign_oca_button").click();
            await signer.locator(".o_pan_sign_page h2").waitFor({timeout: 30000});
            check((await signer.locator(".o_pan_sign_parts a").count()) === 4, "not each apart");
            await fits(signer, "the page after signing");
            await shot(signer, `signed-${width}`);
            const part = await signer.locator(".o_pan_sign_parts a").nth(1).getAttribute("href");
            check((await fetch(URL_BASE + part)).headers.get("content-type") === "application/pdf", "no PDF");
            check((await download(url)).length > 1000, "no signed PDF");
            await visitor.close();
        });

        await report.scenario("E02", `Schedule, cancel it and send now, on a ${where}`, async () => {
            const ann = await person(odoo, `Ann ${Date.now()}`);
            const at = new Date(Date.now() + 2 * 86400000).toISOString().slice(0, 19).replace("T", " ");
            const id = await send(odoo, [ann], {scheduled_on: at});
            check((await request(id, ["state"])).state === "1_draft", "sent at once");
            await openRequest(page, id);
            check(await page.locator(".alert [name=pan_scheduled_on]").isVisible(), "does not say when");
            await fits(page, "the request");
            await shot(page, `scheduled-${width}`);
            await press(page, "action_pan_cancel_schedule");
            await settled(page);
            check(!(await request(id, ["pan_scheduled_on"])).pan_scheduled_on, "still scheduled");
            await press(page, "action_pan_schedule");
            await modal.locator("[name=scheduled_on]").waitFor();
            await shot(page, `schedule-${width}`);
            await modal.getByRole("button", {name: "Discard"}).click();
            await press(page, "action_send");
            await settled(page);
            check(await link(odoo, ann), "no mail");
        });

        await report.scenario("E03", `Two people sign in person on a ${where}: no mail before, and the log says so`, async () => {
            const people = [await person(odoo, `Ann ${Date.now()}`), await person(odoo, `Bob ${Date.now()}`)];
            const id = await send(odoo, people, {in_person: true});
            for (const one of people) check(!(await link(odoo, one)), "a link was mailed");
            await openRequest(page, id);
            await press(page, "action_pan_in_person");
            for (const one of people) {
                const button = page.locator(".o_pan_sign_hand_over", {hasText: one.name});
                await button.waitFor();
                await fits(page, "the page to hand over");
                await shot(page, `in-person-${width}`);
                await button.click();
                await signFrame(page).locator(".o_sign_oca_ready").waitFor({state: "attached", timeout: 60000});
                await fillSignature(page);
                await page.locator("#sign_oca_button").click();
                await page.locator(".o_pan_sign_page h2").waitFor({timeout: 30000});
                await shot(page, `in-person-signed-${width}`);
                const next = page.locator(".o_pan_sign_next");
                if (one === people[0]) await next.click();
                else check(!(await next.count()), "somebody else has to sign");
            }
            check((await request(id, ["state"])).state === "2_signed", "not signed");
            const logs = await odoo.search("sign.oca.request.log", [["request_id", "=", id], ["action", "=", "sign"]], ["pan_note"]);
            check(logs.length === 2 && logs.every((l) => l.pan_note.startsWith("In person")), JSON.stringify(logs));
        });

        await report.scenario("E04", `Ask somebody else on a ${where}: the first link is dead`, async () => {
            const [ann, bob] = [await person(odoo, `Ann ${Date.now()}`), await person(odoo, `Bob ${Date.now()}`)];
            const id = await send(odoo, [ann], {may_replace: true});
            const first = await link(odoo, ann);
            await openRequest(page, id);
            await shot(page, `replace-request-${width}`);
            await page.locator("[name=action_pan_replace]").first().click();
            await modal.locator("[name=partner_id] input").waitFor();
            await settled(page);
            await pick(page, modal.locator("[name=partner_id] input"), bob);
            check((await modal.locator("[name=email] input").inputValue()) === bob.email, "not the address of the new signer");
            await shot(page, `replace-${width}`);
            await modal.getByRole("button", {name: "Replace", exact: true}).click();
            await modal.waitFor({state: "detached", timeout: 15000});
            check(!(await fetch(first).then((r) => r.text())).includes("sign_oca_backend"), "the old link opens");
            await signByHttp(await link(odoo, bob));
            check((await request(id, ["state"])).state === "2_signed", "not signed");
        });

        await report.scenario("E05", `From the menu of any record, on a ${where}`, async () => {
            const ann = await person(odoo, `Ann ${Date.now()}`);
            await page.goto(`${URL_BASE}/odoo/res.partner/${ann.id}`);
            await page.locator(".o_form_view").waitFor();
            await settled(page);
            await page.locator(".o_cp_action_menus .dropdown-toggle").first().click();
            await shot(page, `menu-${width}`);
            await page.locator(".o_pan_sign_send_record").click();
            await modal.locator("[name=signer_ids]").waitFor();
            await settled(page);
            check((await modal.locator("[name=signer_ids]").textContent()).includes(ann.name), "the contact is not proposed");
            await shot(page, `any-record-${width}`);
            await page.goto(`${URL_BASE}/odoo/res.users/2`);
            await page.locator(".o_form_view").waitFor();
            await settled(page);
            await page.locator(".o_cp_action_menus .dropdown-toggle").first().click();
            check(!(await page.locator(".o_pan_sign_send_record").count()), "offered on a user");
        });

        await report.scenario("E06", `A template to three contacts from their list, and the overview, on a ${where}`, async () => {
            const mark = `Many ${Date.now()}`;
            const people = [];
            for (const n of [1, 2, 3]) people.push(await person(odoo, `${mark} ${n}`));
            const name = `Privacy ${Date.now()}`;
            const id = await template(name);
            await page.goto(`${URL_BASE}/odoo/sign.oca.template/${id}`);
            await page.locator(".o_form_view").waitFor();
            await settled(page);
            await fits(page, "the template");
            await shot(page, `template-${width}`);
            const [{id: many}] = await odoo.search("ir.actions.act_window", [["res_model", "=", "pan.sign.many"]], ["id"]);
            const context = {active_model: "res.partner", active_ids: people.map((p) => p.id)};
            const made = await odoo.call("pan.sign.many", "create", [[{template_id: id}]], {context});
            const {domain} = await odoo.call("pan.sign.many", "action_send", [made]);
            const requests = await odoo.search("sign.oca.request", domain, ["state"]);
            check(requests.length === 3 && requests.every((r) => r.state === "0_sent"), JSON.stringify(requests));
            check(many, "no action on contacts");
            const [{id: list}] = await odoo.search("ir.actions.act_window", [["name", "=", "Sign Requests"], ["domain", "=", "[]"]], ["id"]);
            await page.goto(`${URL_BASE}/odoo/action-${list}`);
            await page.locator(".o_kanban_view .o_pan_sign_signer").first().waitFor();
            await fits(page, "the requests");
            await shot(page, `requests-${width}`);
            if (width >= 500) {
                await page.locator(".o_switch_view.o_list").click();
                await page.locator(".o_list_view .o_pan_sign_signer").first().waitFor();
                await settled(page);
                await shot(page, `requests-list-${width}`);
                await page.goto(`${URL_BASE}/odoo/action-base.action_partner_form?view_type=list`);
                await page.locator(".o_list_view .o_data_row").first().waitFor();
                await settled(page);
                await page.locator(".o_searchview_input").pressSequentially(mark);
                await page.keyboard.press("Enter");
                await page.locator(".o_facet_value").first().waitFor();
                await settled(page);
                await page.locator(".o_list_view thead .o_list_record_selector input").check();
                await page.locator(".o_cp_action_menus .dropdown-toggle", {hasText: "Actions"}).click();
                await page.locator(".o-dropdown--menu").getByText("Send for Signature").click();
                await modal.locator("[name=partner_ids]").waitFor();
                await settled(page);
                check((await modal.locator("[name=partner_ids] .o_tag").count()) === 3, "not the three that were picked");
                await modal.locator("[name=template_id] input").fill(name);
                await page.locator(".o-autocomplete--dropdown-item", {hasText: name}).first().click();
                await settled(page);
                await shot(page, `many-${width}`);
                await modal.getByRole("button", {name: "Send", exact: true}).click();
                await modal.waitFor({state: "detached", timeout: 30000});
                await settled(page);
                await shot(page, `many-overview-${width}`);
                check((await page.locator(".o_data_row").count()) === 3, "not one for each");
            }
        });

        await report.scenario("E07", `Templates: a star, the counters and the menu, on a ${where}`, async () => {
            const name = `Star ${Date.now()}`;
            const id = await template(name, 2);
            const [{id: action}] = await odoo.search("ir.actions.act_window", [["res_model", "=", "sign.oca.template"]], ["id"], {limit: 1});
            await page.goto(`${URL_BASE}/odoo/action-${action}`);
            const card = page.locator(".o_kanban_record", {hasText: name});
            await card.waitFor();
            await card.locator(".o_favorite").click();
            await settled(page);
            check((await odoo.read("sign.oca.template", id, ["pan_is_favorite"])).pan_is_favorite, "no star");
            await fits(page, "the templates");
            await shot(page, `templates-${width}`);
            await card.locator(".o_dropdown_kanban .dropdown-toggle, .o_dropdown_kanban button").first().click({force: true});
            await page.locator(".o-dropdown--menu").getByText("Duplicate").waitFor();
            await shot(page, `template-menu-${width}`);
            await page.locator(".o-dropdown--menu").getByText("Duplicate").click();
            await page.locator(".o_form_view").waitFor();
            await settled(page);
            check((await odoo.search("sign.oca.template", [["name", "=", `${name} (copy)`]], ["item_ids"]))[0].item_ids.length === 2, "the fields did not come along");
        });

        await report.scenario("E15", `The signers of a request, on a ${where}: name, status and buttons are in view`, async () => {
            const people = [];
            for (const name of ["Alexandra Vandenbroucke-Peeters", "Bo"]) people.push(await person(odoo, `${name} ${Date.now()}`));
            const made = await send(odoo, people, {may_replace: true});
            await openRequest(page, made);
            const table = page.locator("[name=signer_ids]");
            await table.scrollIntoViewIfNeeded();
            await settled(page);
            await shot(page, `signers-${width}`);
            for (const what of ["[name=partner_id]", "[name=pan_status]", "button[name=action_pan_replace]"]) {
                const box = await table.locator(`.o_data_row ${what}`).first().boundingBox();
                check(box && box.x >= 0 && box.x + box.width <= width, `${what} is not in view`);
            }
            const steps = await page.locator(".o_statusbar_status button:visible").evaluateAll((all) =>
                all.map((el) => [el.getBoundingClientRect().x, el.textContent.trim()]).sort((a, b) => a[0] - b[0]).map((step) => step[1])
            );
            if (width >= 500) check(steps.filter(Boolean).join() === "Draft,Sent,Signed", steps.join());
        });

        await report.scenario("L07", `Share link, on a ${where}: open after Create Link only`, async () => {
            const id = await template(`Shared ${Date.now()}`);
            const links = () => odoo.search("pan.sign.share", [["template_id", "=", id]], ["state"]);
            const start = async () => {
                await page.goto(`${URL_BASE}/odoo/sign.oca.template/${id}`);
                await page.locator(".o_form_view").waitFor();
                const button = page.locator("button[name=action_pan_share]:visible");
                if (!(await button.count())) await page.locator(".o-form-buttonbox .o_button_more, .o_control_panel .o_button_more").first().click();
                await button.first().click();
                await modal.locator("[name=max_copies]").waitFor();
                await settled(page);
            };
            await start();
            await shot(page, `share-new-${width}`);
            await modal.getByRole("button", {name: "Discard"}).click();
            await modal.waitFor({state: "detached"});
            check(!(await links()).length, "a link after Discard");
            await start();
            await modal.getByRole("button", {name: "Create Link"}).click();
            await modal.locator("[name=url]").waitFor();
            await settled(page);
            await shot(page, `share-made-${width}`);
            check((await modal.locator("[name=url]").innerText()).includes("/pan_sign/share/"), "no link");
            check((await links()).length === 1, "not one link");
        });

        await report.scenario("E08", `The settings, on a ${where}`, async () => {
            await page.goto(`${URL_BASE}/odoo/settings#sign_oca`);
            await page.locator(".o_form_view.o_xxl_form_view, .o_form_view").first().waitFor();
            await settled(page);
            await page.locator(".settings_tab [data-key=sign_oca]").first().click();
            await page.locator("[name=pan_sign_terms] input").check();
            await page.locator("[name=pan_sign_terms_url] input").waitFor();
            check(!(await page.locator("[name=sign_oca_send_sign_request_copy]").count()), "a setting that does nothing");
            await shot(page, `settings-${width}`);
        });
        await page.context().close();
    }
    await report.scenario("E09", "No script errors on any of these screens", async () => {
        check(!crashes.length, crashes.join(" | "));
    });
    await browser.close();
    report.end();
})();
