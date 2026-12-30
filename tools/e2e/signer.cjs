// The signer: somebody outside, without a login, with only the link in the mail.
const {Odoo, Report, URL_BASE, check, chromium, download, fillSignature, inkBox, link, makePdf, open, person, render, send, sign, signByHttp, signFrame} = require("./lib.cjs");

const heading = (page) => page.locator(".o_pan_sign_page h2");
const button = (page) => page.locator("#sign_oca_button");
const blue = (r, g, b) => b - Math.max(r, g) > 40;

(async () => {
    const report = new Report();
    const odoo = await new Odoo("admin").connect();
    const browser = await chromium.launch();
    const state = async (id) => (await odoo.read("sign.oca.request", id, ["state"])).state;
    const signs = async (id) =>
        (await odoo.search("sign.oca.request.log", [["request_id", "=", id], ["action", "=", "sign"]], ["id"])).length;
    /** A fresh browser, a new request for one signer, and whatever went wrong on the page. */
    async function visit(run, {name = "Ann Signer", options = {}, context = {}, extra} = {}) {
        const visitor = await browser.newContext({viewport: {width: 1280, height: 900}, ...context});
        const page = await visitor.newPage();
        const crashes = [];
        page.on("pageerror", (error) => crashes.push(String(error)));
        try {
            const signer = await person(odoo, name, extra);
            const request = await send(odoo, [signer], options);
            await run({page, visitor, signer, request, url: await link(odoo, signer), crashes});
        } finally {
            await visitor.close();
        }
    }

    await report.scenario("S01", "Type a signature, sign, download the signed PDF", () =>
        visit(async ({page, request, url, crashes}) => {
            await sign(page, url);
            check((await heading(page).innerText()).startsWith("You signed"), "no thank you page");
            check((await state(request)) === "2_signed", "not signed");
            const pages = render(await download(url));
            check(pages.length === 3, `${pages.length} pages: document, signature page and audit trail expected`);
            const ink = inkBox(pages[1], blue);
            check(ink && ink[0] >= 9 && ink[2] <= 51 && ink[1] >= 24 && ink[3] <= 36, `signature at ${ink}`);
            check(!crashes.length, crashes.join());
        })
    );
    await report.scenario("S02", "Draw a signature with the mouse", () =>
        visit(async ({page, url}) => {
            await sign(page, url, "draw");
            check(inkBox(render(await download(url))[1], blue), "nothing drawn on the page");
        })
    );
    await report.scenario("S03", "A phone, by touch: draw, sign, nothing off the screen", () =>
        visit(
            async ({page, visitor, url, request}) => {
                await open(page, url);
                const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
                check(wide <= 0, `${wide} px wider than the screen`);
                const said = await page.locator(".o_pan_sign_info").innerText();
                check(await page.locator(".o_pan_sign_info").isVisible(), "who asks is not on the screen");
                check(said.includes("Ann Signer"), said);
                await signFrame(page).locator(".o_sign_sign_item_navigator").tap();
                const dialog = page.locator(".modal");
                await dialog.waitFor();
                await page.waitForTimeout(400);
                await dialog.getByText("Draw", {exact: true}).tap();
                await page.waitForTimeout(300);
                const box = await dialog.locator("canvas").boundingBox();
                check(box.x >= 0 && box.x + box.width <= 390, "the drawing area is off the screen");
                const touch = await visitor.newCDPSession(page);
                const at = (x, y) => [{x: box.x + box.width * x, y: box.y + box.height * y}];
                await touch.send("Input.dispatchTouchEvent", {type: "touchStart", touchPoints: at(0.2, 0.7)});
                for (let i = 1; i <= 10; i++)
                    await touch.send("Input.dispatchTouchEvent", {type: "touchMove", touchPoints: at(0.2 + i * 0.06, 0.7 - (i % 5) * 0.1)});
                await touch.send("Input.dispatchTouchEvent", {type: "touchEnd", touchPoints: []});
                // Two touches at once would be a double tap.
                await page.waitForTimeout(1200);
                await dialog.locator(".modal-footer .btn-primary").tap();
                await dialog.waitFor({state: "detached"});
                await button(page).tap({timeout: 5000});
                await heading(page).waitFor();
                check((await state(request)) === "2_signed", "not signed");
            },
            {context: {viewport: {width: 390, height: 844}, hasTouch: true, isMobile: true}}
        )
    );
    await report.scenario("S04", "Open the link again after signing: download, not sign", () =>
        visit(async ({page, url}) => {
            await signByHttp(url);
            await page.goto(url);
            check((await heading(page).innerText()).startsWith("You signed"), "asked to sign again");
            const [file] = await Promise.all([page.waitForEvent("download"), page.locator(".o_pan_sign_download").click()]);
            check(file.suggestedFilename().endsWith("(signed).pdf"), file.suggestedFilename());
        })
    );
    await report.scenario("S05", "Sign in two tabs: one signature, and the second tab says so", () =>
        visit(async ({page, visitor, url, request}) => {
            const other = await visitor.newPage();
            await open(page, url);
            await open(other, url);
            await fillSignature(page);
            await fillSignature(other);
            await button(page).click();
            await heading(page).waitFor();
            await button(other).click();
            await heading(other).waitFor({timeout: 10000});
            check((await signs(request)) === 1, "signed more than once");
        })
    );
    await report.scenario("S06", "Double click on Sign: one signature", () =>
        visit(async ({page, url, request}) => {
            await open(page, url);
            await fillSignature(page);
            await button(page).dblclick();
            await heading(page).waitFor();
            check((await signs(request)) === 1, "signed more than once");
        })
    );
    await report.scenario("S07", "Offline on Sign: told, nothing lost, Sign works once back", () =>
        visit(async ({page, visitor, url, request}) => {
            await open(page, url);
            await fillSignature(page);
            await visitor.setOffline(true);
            await button(page).click();
            await page.locator(".o_notification, .modal").first().waitFor({timeout: 10000});
            check((await state(request)) === "0_sent", "signed without a connection");
            await visitor.setOffline(false);
            await page.locator(".modal .btn-primary").click({timeout: 500}).catch(() => {});
            await button(page).click({timeout: 5000});
            await heading(page).waitFor();
        })
    );
    await report.scenario("S08", "Signed, but the answer got lost: Sign again shows it is signed", () =>
        visit(async ({page, url, request}) => {
            await open(page, url);
            await fillSignature(page);
            let lost = 0;
            await page.route("**/sign_oca/sign/**", async (route) => {
                if (lost++) return route.continue();
                await route.fetch();
                await route.abort("connectionreset");
            });
            await button(page).click();
            await page.waitForTimeout(1500);
            check((await signs(request)) === 1, "the first try did not reach Odoo");
            await page.locator(".modal .btn-primary").click({timeout: 500}).catch(() => {});
            await button(page).click({timeout: 5000});
            await heading(page).waitFor({timeout: 10000});
            check((await signs(request)) === 1, "signed twice");
        })
    );
    await report.scenario("S09", "Back after signing does not offer to sign again", () =>
        visit(async ({page, url}) => {
            await sign(page, url);
            await page.goto(`${URL_BASE}/web/login`);
            await page.goBack();
            await heading(page).waitFor({timeout: 10000});
        })
    );
    await report.scenario("S10", "Refresh half way: start again and sign", () =>
        visit(async ({page, url}) => {
            await open(page, url);
            await fillSignature(page);
            await page.reload();
            await sign(page, url);
        })
    );
    await report.scenario("S11", "Without a signature there is no Sign button", () =>
        visit(async ({page, url}) => {
            await open(page, url);
            await page.waitForTimeout(500);
            check(!(await button(page).isVisible()), "Sign can be pressed");
        })
    );
    await report.scenario("S12", "An empty drawing cannot be adopted; Esc fills in nothing", () =>
        visit(async ({page, url}) => {
            await open(page, url);
            await signFrame(page).locator('[data-field="1"] > div').click();
            const dialog = page.locator(".modal");
            await dialog.getByText("Draw", {exact: true}).click();
            await page.waitForTimeout(300);
            check(await dialog.locator(".modal-footer .btn-primary").isDisabled(), "an empty signature is taken");
            await page.keyboard.press("Escape");
            await dialog.waitFor({state: "detached"});
            check(!(await button(page).isVisible()), "Sign can be pressed");
        })
    );
    await report.scenario("S13", "Cancelled while the page is open: told on Sign, nothing signed", () =>
        visit(async ({page, url, request}) => {
            await open(page, url);
            await fillSignature(page);
            await odoo.call("sign.oca.request", "cancel", [[request]]);
            await button(page).click();
            const said = await page.locator(".o_pan_sign_page").innerText({timeout: 10000});
            check(said.includes("can no longer be signed"), said);
            check((await signs(request)) === 0, "signed after cancelling");
        })
    );
    await report.scenario("S31", "The quotation changes while the page is open: told on Sign, nothing signed", async () => {
        const customer = await person(odoo, `Customer ${Date.now()}`);
        const [product] = await odoo.search("product.product", [["sale_ok", "=", true]], ["id"], {limit: 1});
        const quote = await odoo.create("sale.order", {partner_id: customer.id, order_line: [[0, 0, {product_id: product.id, price_unit: 100}]]});
        const visitor = await browser.newContext({viewport: {width: 1280, height: 900}});
        const page = await visitor.newPage();
        try {
            const request = await send(odoo, [customer], {record: ["sale.order", quote], source: "report"});
            await open(page, await link(odoo, customer));
            await fillSignature(page);
            const [line] = await odoo.search("sale.order.line", [["order_id", "=", quote]], ["id"]);
            await odoo.call("sale.order.line", "write", [[line.id], {price_unit: 150}]);
            await button(page).click();
            const said = await page.locator(".o_pan_sign_page").innerText({timeout: 10000});
            check(said.includes("This quotation changed. Ask for a new one."), said);
            check((await signs(request)) === 0, "signed at the old price");
        } finally {
            await visitor.close();
        }
    });
    await report.scenario("S14", "A link that is cancelled, wrong, or of another signer opens nothing", () =>
        visit(async ({page, url, request}) => {
            const [, id, token] = /document\/(\d+)\/(.+)$/.exec(url);
            const other = await person(odoo, "Bob Signer");
            await send(odoo, [other]);
            const [, otherId] = /document\/(\d+)\//.exec(await link(odoo, other));
            for (const bad of [`${id}/${token.replace(/.$/, (c) => (c === "0" ? "1" : "0"))}`, `${otherId}/${token}`, `99999999/${token}`]) {
                await page.goto(`${URL_BASE}/sign_oca/document/${bad}`);
                check((await heading(page).innerText()) === "This link does not work", bad);
                const content = await fetch(`${URL_BASE}/sign_oca/content/${bad}`, {redirect: "manual"});
                check(content.status === 404, `the document came with ${content.status}`);
            }
            await odoo.call("sign.oca.request", "cancel", [[request]]);
            await page.goto(url);
            check((await page.locator(".o_pan_sign_page").innerText()).includes("can no longer be signed"), "cancelled, but opens");
            const content = await fetch(url.replace("/document/", "/content/"), {redirect: "manual"});
            check(content.status === 404, "the document of a cancelled request is still handed out");
        })
    );
    await report.scenario("S15", "Past its last day: says until when", () =>
        visit(async ({page, url, request}) => {
            await odoo.call("sign.oca.request", "write", [[request], {pan_valid_until: "2020-01-31"}]);
            await page.goto(url);
            const said = await page.locator(".o_pan_sign_page").innerText();
            check(/could be signed until .*2020/.test(said), said);
        })
    );
    await report.scenario("S16", "Refuse with a reason, back first, then press twice", () =>
        visit(async ({page, url, request}) => {
            await open(page, url);
            await page.locator(".o_pan_sign_refuse").click();
            await page.getByText("Back", {exact: true}).click();
            await page.locator(".o_pan_sign_refuse").click();
            await page.fill("#reason", "The price <b>is wrong</b> 🙂");
            await page.locator("form button[type=submit]").dblclick();
            await page.waitForLoadState("networkidle");
            check((await page.locator(".o_pan_sign_page").innerText()).includes("You refused"), "not told");
            check((await state(request)) === "3_cancel", "still open");
            const [refused] = await odoo.search("sign.oca.request", [["id", "=", request]], ["pan_refusal"]);
            check(refused.pan_refusal.includes("<b>is wrong</b>"), refused.pan_refusal);
        })
    );
    for (const [id, name, alone] of [
        ["S17", "王小明", false],
        ["S18", "محمد علي", false],
        ["S19", "Zoë Łukasz Ελένη Борис", true],
        ["S20", `<img src=x onerror=alert(1)> & "Co" 🙂`, false],
        ["S21", "A".repeat(500), true],
    ]) {
        await report.scenario(id, `A signer called ${name.slice(0, 30)} can sign`, () =>
            visit(
                async ({page, url, crashes}) => {
                    page.on("dialog", (d) => crashes.push(`script ran: ${d.message()}`) && d.dismiss());
                    await open(page, url);
                    if (!alone || name.length > 100) {
                        await signFrame(page).locator('[data-field="2"] input').fill("Printed Name");
                    }
                    await fillSignature(page);
                    await button(page).click();
                    await heading(page).waitFor({timeout: 15000});
                    check(!crashes.length, crashes.join());
                },
                {name}
            )
        );
    }
    await report.scenario("S22", "200 pages: Start goes to the field, and it signs", () =>
        visit(
            async ({page, url}) => {
                await open(page, url);
                const start = Date.now();
                const go = signFrame(page).locator(".o_sign_sign_item_navigator");
                await go.click();
                await page.locator(".modal").waitFor({timeout: 15000});
                await page.waitForTimeout(500);
                await page.locator(".modal .modal-footer .btn-primary").click();
                await button(page).click();
                await heading(page).waitFor({timeout: 60000});
                check(Date.now() - start < 40000, `${Date.now() - start} ms`);
                check(render(await download(url), 10).length === 202, "pages are missing");
            },
            {options: {pdf: makePdf(Array(200).fill({}))}}
        )
    );
    await report.scenario("S23", "Form fields of the PDF: nothing to type in, and still there once signed", () =>
        visit(
            async ({page, url}) => {
                await open(page, url);
                await page.waitForTimeout(500);
                check(!(await signFrame(page).locator(".annotationLayer input").count()), "what is typed here would be lost");
                await signByHttp(url);
                const [first] = render(await download(url), 72);
                const x = (v) => Math.round((v * first.w) / 595);
                let ink = 0;
                for (let row = Math.round(first.h * (1 - 620 / 842)); row < first.h * (1 - 600 / 842); row++)
                    for (let col = x(100); col < x(300); col++) ink += first.data[(row * first.w + col) * 3] < 128;
                check(ink > 50, `the value of the field is gone (${ink})`);
            },
            {options: {pdf: makePdf([{form: true}]), placement: "last_page"}}
        )
    );
    await report.scenario("S24", "Next leaves a checkbox as it is; several signatures take one drawing", () =>
        visit(
            async ({page, url: _none, request, signer}) => {
                const field = async (type) =>
                    (await odoo.search("sign.oca.field", [["field_type", "=", type]], ["id"], {limit: 1}))[0].id;
                const place = (y, field_id, required) =>
                    odoo.call("sign.oca.request", "add_item", [[request], {page: 1, position_x: 10, position_y: y, width: 25, height: 5, field_id, required}]);
                const signature = await field("signature");
                await place(5, await field("check"), false);
                await place(20, signature, true);
                await place(35, signature, true);
                await odoo.call("sign.oca.request", "action_send", [[request]]);
                await open(page, await link(odoo, signer));
                const next = signFrame(page).locator(".o_sign_sign_item_navigator");
                // It goes to what has to be filled in: past the box, to the signature.
                await next.click();
                await page.locator(".modal").waitFor();
                await page.keyboard.press("Escape");
                await page.locator(".modal").waitFor({state: "detached"});
                const box = signFrame(page).locator(".o_sign_oca_field input[type=checkbox]");
                check(!(await box.isChecked()), "Next ticked the box for the signer");
                await box.click();
                check(await box.isChecked(), "the signer cannot tick the box");
                await signFrame(page).locator('[data-field="2"] > div').click();
                await page.waitForTimeout(500);
                await page.locator(".modal .modal-footer .btn-primary").click();
                await page.locator(".modal").waitFor({state: "detached"});
                check(!(await button(page).isVisible()), "the second field was filled in by itself");
                await signFrame(page).locator('[data-field="3"] > div').click();
                await button(page).click({timeout: 5000});
                await heading(page).waitFor();
            },
            {options: {placement: "manual"}}
        )
    );
    await report.scenario("S25", "Two signers with the page open at the same time: both are in the PDF", async () => {
        const [ann, bob] = [await person(odoo, "Ann Signer"), await person(odoo, "Bob Signer")];
        const request = await send(odoo, [ann, bob]);
        const urls = [await link(odoo, ann), await link(odoo, bob)];
        const pages = [];
        for (const url of urls) {
            const page = await browser.newPage();
            pages.push(page);
            await open(page, url);
            await fillSignature(page);
        }
        await Promise.all(pages.map((page) => button(page).click()));
        await Promise.all(pages.map((page) => heading(page).waitFor({timeout: 30000})));
        await Promise.all(pages.map((page) => page.close()));
        check((await state(request)) === "2_signed", "not complete");
        const ink = inkBox(render(await download(urls[0]))[1], blue);
        check(ink[1] < 36 && ink[3] > 43, `only one signature: ${ink}`);
    });
    await report.scenario("S26", "Signing order: the second is asked after the first, not before", async () => {
        const [ann, bob] = [await person(odoo, "Ann Signer"), await person(odoo, "Bob Signer")];
        const request = await send(odoo, [ann, bob], {in_order: true});
        check(!(await link(odoo, bob)), "the second has a link already");
        const page = await browser.newPage();
        await sign(page, await link(odoo, ann));
        const second = await link(odoo, bob);
        check(second, "the second was not asked");
        await sign(page, second);
        await page.close();
        check((await state(request)) === "2_signed", "not complete");
    });
    await report.scenario("S27", "A slow line: the page comes, and Sign pressed again and again signs once", () =>
        visit(async ({page, visitor, url, request}) => {
            const line = await visitor.newCDPSession(page);
            await line.send("Network.emulateNetworkConditions", {offline: false, latency: 400, downloadThroughput: 200000, uploadThroughput: 50000});
            await open(page, url);
            await fillSignature(page);
            await button(page).click();
            await button(page).click({force: true, timeout: 500}).catch(() => {});
            await heading(page).waitFor({timeout: 60000});
            check((await signs(request)) === 1, "signed twice");
        })
    );
    await report.scenario("S28", "Text typed and Sign pressed at once: the text is in the document", () =>
        visit(async ({page, url, request}) => {
            await open(page, url);
            await fillSignature(page);
            await signFrame(page).locator('[data-field="2"] input').fill("Just Typed");
            await button(page).click();
            await heading(page).waitFor();
            const {signatory_data: data} = await odoo.read("sign.oca.request", request, ["signatory_data"]);
            check(Object.values(data).some((item) => item.value === "Just Typed"), "typed text lost");
        })
    );
    await report.scenario("S29", "The sender signs as well: gets a mail too", async () => {
        const [me] = await odoo.search("res.users", [["login", "=", "admin"]], ["partner_id"]);
        const other = await person(odoo, "Ann Signer");
        const own = {id: me.partner_id[0]};
        await send(odoo, [own, other]);
        const [message] = await odoo.search("mail.message", [["partner_ids", "in", [own.id]], ["subject", "like", "Please sign"]], ["id"], {limit: 1, order: "id desc"});
        check(message, "no invitation");
        const sent = await odoo.search("mail.notification", [["mail_message_id", "=", message.id], ["res_partner_id", "=", own.id]], ["notification_type"]);
        check(sent.length, "the invitation reaches nobody");
    });
    await report.scenario("S30", "The question for the location is left open: signs all the same", () =>
        visit(async ({page, url}) => {
            await page.addInitScript(() => {
                navigator.geolocation.getCurrentPosition = () => {};
            });
            await open(page, url);
            await fillSignature(page);
            await button(page).click();
            await heading(page).waitFor({timeout: 20000});
        })
    );
    await report.scenario("S32", "The phone is turned before Next: one window, and it signs", () =>
        visit(
            async ({page, url, request}) => {
                await open(page, url);
                await page.waitForTimeout(1500);
                await page.setViewportSize({width: 844, height: 390});
                await page.waitForTimeout(2500);
                await signFrame(page).locator(".o_sign_sign_item_navigator").tap();
                await page.locator(".modal").first().waitFor();
                await page.waitForTimeout(1000);
                check((await page.locator(".modal").count()) === 1, "more than one window for one signature");
                await page.locator(".modal .modal-footer .btn-primary").tap();
                await page.setViewportSize({width: 390, height: 844});
                await page.waitForTimeout(2500);
                check((await signFrame(page).locator(".o_sign_oca_field img").count()) === 1, "the signature is gone");
                await button(page).tap({timeout: 5000});
                await heading(page).waitFor();
                check((await state(request)) === "2_signed", "not signed");
            },
            {context: {viewport: {width: 390, height: 844}, hasTouch: true, isMobile: true}}
        )
    );
    await report.scenario("S33", "Reads 30 pages with a field on the first and the last: Next opens one window each time", () =>
        visit(
            async ({page, url: _none, request, signer}) => {
                const [{id: field_id}] = await odoo.search("sign.oca.field", [["field_type", "=", "signature"]], ["id"], {limit: 1});
                for (const number of [1, 30])
                    await odoo.call("sign.oca.request", "add_item", [[request], {page: number, position_x: 10, position_y: 40, width: 25, height: 5, field_id, required: true}]);
                await odoo.call("sign.oca.request", "action_send", [[request]]);
                await open(page, await link(odoo, signer));
                const viewer = page.frames()[1];
                // Read it all, so that the viewer lets go of the first page, and go back.
                for (const number of [...Array(30).keys()].map((n) => n + 1).concat(1)) {
                    await viewer.evaluate((n) => (window.PDFViewerApplication.page = n), number);
                    await page.waitForTimeout(150);
                }
                await page.waitForTimeout(2500);
                const next = signFrame(page).locator(".o_sign_sign_item_navigator");
                await next.click();
                await page.locator(".modal").first().waitFor();
                await page.waitForTimeout(1000);
                check((await page.locator(".modal").count()) === 1, "more than one window for one signature");
                await page.locator(".modal .modal-footer .btn-primary").click();
                await page.waitForTimeout(500);
                await next.click();
                await button(page).click({timeout: 15000});
                await heading(page).waitFor({timeout: 30000});
            },
            {options: {placement: "manual", pdf: makePdf(Array(30).fill({}))}}
        )
    );
    await browser.close();
    report.end();
})().catch((error) => {
    console.log("FAIL", error);
    process.exit(1);
});
