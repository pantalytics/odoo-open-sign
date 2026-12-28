// Every type of field: placed in the editor, filled in on a screen and on a phone, and in
// the signed PDF where it was placed. SHOTS=/some/folder keeps pictures of the screens.
const {Odoo, Report, URL_BASE, check, chromium, download, inkIn, link, makePdf, open, person, render, send, signByHttp, signFrame} = require("./lib.cjs");

const PAGES = [
    ["A4", {}],
    ["turned 90", {rotate: 90}],
    ["turned 180", {rotate: 180}],
    ["turned 270", {rotate: 270}],
    ["cropped", {crop: [50, 100, 450, 700]}],
    ["cropped and turned 90", {crop: [50, 100, 450, 700], rotate: 90}],
    ["origin not at zero, turned 270", {x: 100, y: 200, rotate: 270}],
];
// Where each one goes, away from the text in the middle of the page.
const PLACES = {
    pan_textarea: {position_x: 5, position_y: 5, width: 40, height: 10},
    pan_selection: {position_x: 62, position_y: 5, width: 30, height: 5, pan_options: "Blue\nRed"},
    pan_initial: {position_x: 55, position_y: 15, width: 20, height: 6},
    pan_strikethrough: {position_x: 5, position_y: 20, width: 40, height: 4},
    pan_stamp: {position_x: 5, position_y: 65, width: 45, height: 14},
    signature: {position_x: 55, position_y: 65, width: 30, height: 8},
    text: {position_x: 5, position_y: 85, width: 40, height: 4, pan_align: "right"},
    check: {position_x: 55, position_y: 85, width: 5, height: 3},
};
const RADIO = [{position_x: 70, position_y: 85, width: 5, height: 3}, {position_x: 80, position_y: 85, width: 5, height: 3}];
const dark = (r, g, b) => r + g + b < 450;

(async () => {
    const report = new Report();
    const odoo = await new Odoo("admin").connect();
    const browser = await chromium.launch();
    const types = {};
    for (const field of await odoo.search("sign.oca.field", [["default_value", "=", false], ["pan_link", "=", false]], ["field_type"], {order: "id desc"}))
        types[field.field_type] = field.id;
    const add = (request, items, everyPage = false) => odoo.call("sign.oca.request", "pan_add_items", [[request], items, everyPage]);
    const items = async (request) => Object.values((await odoo.read("sign.oca.request", request, ["signatory_data"])).signatory_data);
    const placed = async (request, page = 1) => {
        const made = await add(request, Object.entries(PLACES).map(([kind, place]) => ({...place, page, field_id: types[kind]})));
        const buttons = await add(request, [{...RADIO[0], page, field_id: types.pan_radio}]);
        await odoo.call("sign.oca.request", "pan_update_items", [[request], {[buttons[1].id]: RADIO[1]}]);
        return made.concat(buttons);
    };
    const shot = async (page, name) => {
        if (process.env.SHOTS) await page.screenshot({path: `${process.env.SHOTS}/${name}.png`});
    };
    async function visit(size, run, options = {}) {
        const visitor = await browser.newContext({viewport: size, ...options});
        const page = await visitor.newPage();
        const crashes = [];
        page.on("pageerror", (error) => crashes.push(String(error)));
        try {
            await run(page, visitor);
            check(!crashes.length, crashes.join(" "));
        } finally {
            await visitor.close();
        }
    }

    const signer = await person(odoo, "Ann Signer");
    let images = [];
    await report.scenario("F01", "Every type of field, on pages of any shape, signs", async () => {
        const request = await send(odoo, [signer], {pdf: makePdf(PAGES.map(([, page]) => page)), placement: "manual"});
        for (let page = 1; page <= PAGES.length; page++) await placed(request, page);
        await odoo.call("sign.oca.request", "action_send", [[request]]);
        const url = await link(odoo, signer);
        await signByHttp(url);
        images = render(await download(url), 100);
        const {pan_altered: altered} = await odoo.read("sign.oca.request", request, ["pan_altered"]);
        check(!altered, `altered: ${altered}`);
    });
    for (const [i, [name]] of PAGES.entries()) {
        await report.scenario(`F01.${i + 1}`, `Every type sits in its field: ${name}`, async () => {
            const image = images[i];
            check(image, "not signed");
            const inside = (kind, matches = dark, place = PLACES[kind]) => {
                const all = [place.position_x, place.position_y, place.position_x + place.width, place.position_y + place.height];
                const around = [all[0] - 2.5, all[1] - 1.5, all[2] + 2.5, all[3] + 1.5];
                const ink = inkIn(image, around, matches);
                check(ink, `${kind}: nothing there`);
                check(ink.box[0] >= all[0] - 1 && ink.box[1] >= all[1] - 1 && ink.box[2] <= all[2] + 1 && ink.box[3] <= all[3] + 1, `${kind} is at ${ink.box.map((v) => v.toFixed(1))}, wanted ${all}`);
                return ink;
            };
            for (const kind of Object.keys(PLACES)) inside(kind);
            const wide = (ink) => ((ink.box[2] - ink.box[0]) * image.w) / ((ink.box[3] - ink.box[1]) * image.h);
            check(wide(inside("pan_textarea")) > 1.2, "the lines are turned");
            check(inside("pan_textarea").box[1] < PLACES.pan_textarea.position_y + 3, "the lines do not start at the top");
            check(wide(inside("pan_strikethrough")) > 10, "the line does not go across");
            const initials = inside("pan_initial", (r, g, b) => Math.max(r, b) - g > 60);
            check(Math.abs(wide(initials) - 2) < 0.15, `the initials are stretched: ${wide(initials)}`);
            const red = inside("pan_initial", (r, g, b) => r - g > 60 && r - b > 60);
            check(red.box[0] < initials.box[0] + 0.7 && red.box[1] < initials.box[1] + 0.7 && red.count < initials.count / 3, "the initials are turned");
            check(inside("text").box[2] > 43, "the text is not on the right");
            const [chosen, other] = RADIO.map((place) => inside("pan_radio", dark, place));
            check(chosen.count > other.count * 1.2, "what was chosen does not show");
        });
    }

    for (const [size, options] of [
        [{width: 1440, height: 900}, {}],
        [{width: 390, height: 844}, {hasTouch: true, isMobile: true}],
    ]) {
        await report.scenario(`F02.${size.width}`, `The signer is led past every required field, ${size.width} wide`, () =>
            visit(size, async (page) => {
                const request = await send(odoo, [signer], {placement: "manual"});
                const made = await placed(request);
                const id = Object.fromEntries(made.map((item) => [item.field_type, item.id]));
                const [first] = made.filter((item) => item.field_type === "pan_radio");
                await odoo.call("sign.oca.request", "action_send", [[request]]);
                await open(page, await link(odoo, signer));
                const viewer = signFrame(page);
                const field = (number) => viewer.locator(`[data-field="${number}"]`);
                const next = viewer.locator(".o_sign_sign_item_navigator");
                const press = (what) => (options.hasTouch ? what.tap() : what.click());
                const go = async (kind) => {
                    await press(next);
                    await viewer.locator(`[data-field="${id[kind] === id.pan_radio ? first.id : id[kind]}"].ui-selected`).waitFor({timeout: 5000});
                    await page.waitForTimeout(150);
                };
                await page.waitForTimeout(500);
                await shot(page, `signer-start-${size.width}`);
                await go("pan_textarea");
                await page.keyboard.type("First line");
                await page.keyboard.press("Enter");
                await page.keyboard.type("Second line");
                await go("pan_selection");
                await field(id.pan_selection).locator("select").selectOption("Red");
                await go("pan_initial");
                const dialog = page.locator(".modal");
                await dialog.waitFor();
                await page.waitForTimeout(500);
                await shot(page, `signer-initials-${size.width}`);
                await press(dialog.locator(".modal-footer .btn-primary"));
                await dialog.waitFor({state: "detached"});
                await press(field(id.pan_strikethrough).locator("button"));
                await go("pan_stamp");
                await dialog.waitFor();
                await dialog.locator("textarea").fill("Example Works\nMain Street 1");
                await shot(page, `signer-stamp-${size.width}`);
                await press(dialog.locator(".modal-footer .btn-primary"));
                await dialog.waitFor({state: "detached"});
                await go("signature");
                await dialog.waitFor();
                await page.waitForTimeout(500);
                await press(dialog.locator(".o_web_sign_auto_select_style button"));
                const fonts = page.locator(".o-dropdown--menu .dropdown-item");
                await fonts.nth(2).waitFor();
                await shot(page, `signer-fonts-${size.width}`);
                await press(fonts.nth(2));
                await page.waitForTimeout(400);
                await press(dialog.locator(".modal-footer .btn-primary"));
                await dialog.waitFor({state: "detached"});
                await go("text");
                await page.keyboard.type("Typed");
                await go("check");
                check(!(await field(id.check).locator("input").isChecked()), "ticked for the signer");
                await press(field(id.check).locator("input"));
                await go("pan_radio");
                check(!(await page.locator("#sign_oca_button").isVisible()), "Sign shows too early");
                await press(field(first.id).locator("input"));
                await press(field(id.pan_radio).locator("input"));
                check(!(await field(first.id).locator("input").isChecked()), "two are chosen");
                check(!(await next.isVisible()), "the guide goes on");
                await page.waitForTimeout(300);
                await shot(page, `signer-filled-${size.width}`);
                const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
                check(wide <= 0, "wider than the screen");
                await press(page.locator("#sign_oca_button"));
                await page.locator(".o_pan_sign_page h2").waitFor({timeout: 30000});
                const values = Object.fromEntries((await items(request)).map((item) => [item.id, item.value]));
                check(values[id.pan_textarea] === "First line\nSecond line", values[id.pan_textarea]);
                check(values[id.pan_selection] === "Red", values[id.pan_selection]);
                check(values[id.pan_strikethrough] === true, "not struck out");
                check(values[first.id] === false && values[id.pan_radio] === true, "the other option was signed");
                check(values[id.text] === "Typed", values[id.text]);
                if (process.env.SHOTS) {
                    require("fs").writeFileSync(`${process.env.SHOTS}/signed-${size.width}.pdf`, await download(await link(odoo, signer)));
                }
            }, options)
        );
    }

    await report.scenario("F12", "On a phone: a tap beside a small box, two options close together, a double tap, letters to read", () =>
        visit({width: 390, height: 844}, async (page) => {
            const request = await send(odoo, [signer], {placement: "manual"});
            const [box, text] = await add(request, [
                {position_x: 20, position_y: 30, width: 2, height: 1.4, field_id: types.check, required: false},
                {position_x: 20, position_y: 40, width: 30, height: 2.5, field_id: types.text, required: false},
            ]);
            const pair = await add(request, [{position_x: 20, position_y: 20, width: 2, height: 1.4, field_id: types.pan_radio}]);
            await odoo.call("sign.oca.request", "pan_update_items", [[request], {[pair[1].id]: {position_x: 20, position_y: 22.5, width: 2, height: 1.4}}]);
            await add(request, [{...PLACES.signature, page: 1, field_id: types.signature}]);
            await odoo.call("sign.oca.request", "action_send", [[request]]);
            await open(page, await link(odoo, signer));
            await page.waitForTimeout(800);
            const input = (item) => signFrame(page).locator(`[data-field="${item.id}"] input`);
            const middle = async (item) => {
                const {x, y, width, height} = await input(item).boundingBox();
                return [x + width / 2, y + height / 2, width];
            };
            const [x, y, wide] = await middle(box);
            check(wide < 12, `the box is ${wide} wide, too large for this test`);
            for (const [dx, dy, now] of [[11, 0, true], [-11, 0, false], [0, 11, true], [0, -11, false], [0, 14, false]]) {
                await page.touchscreen.tap(x + dx, y + dy);
                check((await input(box).isChecked()) === now, `a tap ${dx}, ${dy} beside it`);
            }
            const [first, second] = [await middle(pair[0]), await middle(pair[1])];
            check(second[1] - first[1] < 24, "the options are not close together");
            await page.touchscreen.tap(first[0] + 8, first[1] + 3);
            check(await input(pair[0]).isChecked(), "not the nearest option");
            await page.touchscreen.tap(second[0] + 8, second[1] - 3);
            check((await input(pair[1]).isChecked()) && !(await input(pair[0]).isChecked()), "not the other option");
            await page.touchscreen.tap(second[0], second[1]);
            await page.touchscreen.tap(second[0], second[1]);
            await page.waitForTimeout(700);
            await page.touchscreen.tap(first[0], first[1]);
            await page.touchscreen.tap(first[0], first[1]);
            check(await input(pair[0]).isChecked(), "a double tap took the choice away");
            const size = await input(text).evaluate((el) => parseFloat(el.ownerDocument.defaultView.getComputedStyle(el).fontSize));
            check(size >= 11, `letters of ${size} px`);
            await shot(page, "signer-small");
        }, {hasTouch: true, isMobile: true})
    );

    await report.scenario("F03", "Initials: made once, the next empty field takes them; the window goes on being about initials", () =>
        visit({width: 1280, height: 900}, async (page) => {
            const request = await send(odoo, [signer], {placement: "manual", pdf: makePdf([{}, {}, {}])});
            await add(request, [{field_id: types.pan_initial, position_x: 80, position_y: 90}], true);
            await odoo.call("sign.oca.request", "action_send", [[request]]);
            await open(page, await link(odoo, signer));
            const next = signFrame(page).locator(".o_sign_sign_item_navigator");
            await next.click();
            await page.locator(".modal").waitFor();
            await page.waitForTimeout(500);
            await page.locator(".modal .modal-footer .btn-primary").click();
            await page.locator(".modal").waitFor({state: "detached"});
            for (const number of [2, 3]) {
                await next.click();
                await signFrame(page).locator(`[data-field="${number}"] img`).waitFor();
            }
            await page.locator("#sign_oca_button").click();
            await page.locator(".o_pan_sign_page h2").waitFor({timeout: 30000});
            check(new Set((await items(request)).map((item) => item.value)).size === 1, "other initials on another page");
        })
    );

    await report.scenario("F04", "Read only and offered: shown as sent, the offer can be changed", () =>
        visit({width: 1440, height: 900}, async (page) => {
            const stamp = Date.now();
            const linked = await odoo.create("sign.oca.field", {name: `City ${stamp}`, field_type: "text", pan_link: "signer", pan_path: "city", pan_tip: "Check the city"});
            const ann = await person(odoo, "Ann Linked", {city: "Utrecht"});
            const request = await send(odoo, [ann], {placement: "manual"});
            const [fixed, offer] = await add(request, [
                {field_id: linked, position_x: 10, position_y: 10, pan_read_only: true},
                {field_id: linked, position_x: 10, position_y: 20},
            ]);
            await odoo.call("sign.oca.request", "action_send", [[request]]);
            await open(page, await link(odoo, ann));
            check((await signFrame(page).locator(`[data-field="${fixed.id}"]`).innerText()) === "Utrecht", "the fixed value does not show");
            check(!(await signFrame(page).locator(`[data-field="${fixed.id}"] input`).count()), "a fixed value can be typed over");
            const input = signFrame(page).locator(`[data-field="${offer.id}"] input`);
            check((await input.inputValue()) === "Utrecht", "nothing is offered");
            await input.fill("");
            await input.blur();
            await signFrame(page).locator(".o_sign_sign_item_navigator").click();
            await page.waitForTimeout(700);
            check((await signFrame(page).locator(".o_sign_sign_item_navigator").innerText()).toLowerCase() === "check the city", "the tip does not show");
            await input.fill("Breda");
            await input.blur();
            await page.locator("#sign_oca_button").click();
            await page.locator(".o_pan_sign_page h2").waitFor({timeout: 30000});
            const values = Object.fromEntries((await items(request)).map((item) => [item.id, item.value]));
            check(values[fixed.id] === "Utrecht" && values[offer.id] === "Breda", JSON.stringify(values));
            await odoo.call("sign.oca.field", "unlink", [[linked]]);
        })
    );

    await report.scenario("F05", "A colleague who is logged in finds the signature of the last document; without login it is not there", async () => {
        const login = `e2e_${Date.now()}`;
        const [{res_id: internal}] = await odoo.search("ir.model.data", [["module", "=", "base"], ["name", "=", "group_user"]], ["res_id"]);
        const user = await odoo.create("res.users", {name: "Cole League", login, password: login, email: `${login}@example.com`, group_ids: [[6, 0, [internal]]]});
        const [{partner_id: [partner]}] = await odoo.call("res.users", "read", [[user], ["partner_id"]]);
        const cole = {id: partner};
        const adopt = async (page, draw) => {
            await signFrame(page).locator(".o_sign_sign_item_navigator").click();
            const dialog = page.locator(".modal");
            await dialog.waitFor();
            await page.waitForTimeout(500);
            if (draw) {
                await dialog.getByText("Draw", {exact: true}).click();
                await page.waitForTimeout(200);
                const box = await dialog.locator("canvas").boundingBox();
                await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.7);
                await page.mouse.down();
                await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.2, {steps: 8});
                await page.mouse.up();
            } else {
                await shot(page, "signer-kept");
            }
            await page.waitForTimeout(400);
            const ready = !(await dialog.locator(".modal-footer .btn-primary").isDisabled());
            if (ready) await dialog.locator(".modal-footer .btn-primary").click();
            return ready;
        };
        const size = {width: 1280, height: 900};
        await visit(size, async (page) => {
            await page.goto(`${URL_BASE}/web/login`);
            await page.locator("input[name=login]").fill(login);
            await page.locator("input[name=password]").fill(login);
            await page.locator("form.oe_login_form button[type=submit]").click();
            await page.waitForURL(/odoo|web(?!\/login)/);
            const values = [];
            for (const draw of [true, false]) {
                const request = await send(odoo, [cole]);
                await open(page, await link(odoo, cole));
                check(await adopt(page, draw), "the kept signature is not there");
                await page.locator("#sign_oca_button").click();
                await page.locator(".o_pan_sign_page h2").waitFor({timeout: 30000});
                values.push((await items(request)).find((item) => item.field_type === "signature").value);
            }
            check(values[1] && Math.abs(values[1].length - values[0].length) < values[0].length * 0.5, "another signature");
        });
        await send(odoo, [cole]);
        const url = await link(odoo, cole);
        const [, number, token] = /document\/(\d+)\/([0-9a-f-]+)/.exec(url);
        const info = await new Odoo("").post(`/sign_oca/info/${number}/${token}`, {});
        check(!Object.keys(info.pan_sign.kept).length, "whoever has the link gets the signature");
    });

    await report.scenario("F06", "The editor: place, set, select several, copy, paste, duplicate, resize, delete", () =>
        visit({width: 1440, height: 900}, async (page) => {
            const request = await send(odoo, [signer], {placement: "manual", pdf: makePdf([{}, {}, {}])});
            await page.goto(`${URL_BASE}/web/login`);
            await page.locator("input[name=login]").fill("admin");
            await page.locator("input[name=password]").fill("admin");
            await page.locator("form.oe_login_form button[type=submit]").click();
            await page.waitForURL(/odoo|web(?!\/login)/);
            const [{id: list}] = await odoo.search("ir.actions.act_window", [["res_model", "=", "sign.oca.request"], ["view_mode", "like", "form"]], ["id"], {limit: 1});
            await page.goto(`${URL_BASE}/odoo/action-${list}/${request}`);
            await page.getByRole("button", {name: "Place Fields"}).click();
            const frame = page.frameLocator("iframe.o_sign_oca_iframe");
            await frame.locator(".o_sign_oca_ready").waitFor({state: "attached", timeout: 30000});
            const sheet = frame.locator(".page").first();
            const bar = page.locator(".o_pan_editor_bar");
            const settled = () => page.waitForTimeout(700);
            const place = async (name, x, y) => {
                await bar.getByRole("button", {name, exact: true}).click();
                await sheet.click({position: {x, y}});
                await settled();
            };
            await place("Signature", 100, 100);
            await place("Multiline Text", 100, 200);
            await place("Selection", 400, 100);
            const dialog = page.locator(".modal");
            await dialog.waitFor();
            await dialog.getByLabel("Options").fill("Red\nBlue");
            await dialog.getByLabel("Placeholder").fill("Pick a colour");
            await dialog.getByRole("button", {name: "Right"}).click();
            await dialog.getByLabel("Required").uncheck();
            await page.mouse.move(5, 5);
            await page.waitForTimeout(400);
            await shot(page, "editor-window");
            await dialog.getByRole("button", {name: "Save"}).click();
            await dialog.waitFor({state: "detached"});
            await settled();
            const choice = (await items(request)).find((item) => item.field_type === "pan_selection");
            check(choice.pan_options.join() === "Red,Blue" && choice.pan_align === "right" && !choice.required && choice.placeholder === "Pick a colour", JSON.stringify(choice));
            await place("Radio Buttons", 400, 200);
            check((await items(request)).length === 5, "a choice has two buttons");
            await frame.locator(".o_sign_oca_field.o_pan_small").first().click();
            await dialog.getByRole("button", {name: "Add an Option"}).click();
            await dialog.waitFor({state: "detached"});
            await settled();
            check((await items(request)).length === 6, "no third button");
            await place("Initials on every page", 500, 700);
            check((await items(request)).filter((item) => item.field_type === "pan_initial").length === 3, "not on every page");
            await page.keyboard.press("Escape");

            // Draw an area around the signature and the text.
            const box = await sheet.boundingBox();
            await page.mouse.move(box.x + 60, box.y + 60);
            await page.mouse.down();
            await page.mouse.move(box.x + 330, box.y + 300, {steps: 6});
            await page.mouse.up();
            check((await frame.locator(".o_pan_selected").count()) === 2, "the area selects something else");
            await shot(page, "editor-selected");
            await page.keyboard.press("Control+c");
            await page.keyboard.press("Control+v");
            await settled();
            let all = await items(request);
            check(all.length === 11, `${all.length} after pasting two`);
            await bar.getByRole("button", {name: "Duplicate"}).click();
            await settled();
            check((await items(request)).length === 13, "not duplicated");
            await page.keyboard.press("Delete");
            await settled();
            check((await items(request)).length === 11, "not deleted");

            // Several move together, a corner makes one larger.
            // The pasted ones, which lie on top.
            const [first, second] = (await items(request)).filter((item) => ["signature", "pan_textarea"].includes(item.field_type)).slice(-2);
            const one = frame.locator(`[data-field="${first.id}"]`);
            await page.mouse.move(box.x + 60, box.y + 60);
            await page.mouse.down();
            await page.mouse.move(box.x + 330, box.y + 330, {steps: 6});
            await page.mouse.up();
            const grip = await one.boundingBox();
            await page.mouse.move(grip.x + 4, grip.y + 4);
            await page.mouse.down();
            await page.mouse.move(grip.x + 84, grip.y + 304, {steps: 6});
            await page.mouse.up();
            await settled();
            const moved = Object.fromEntries((await items(request)).map((item) => [item.id, item]));
            check(moved[first.id].position_y > first.position_y + 20 && moved[second.id].position_y > second.position_y + 20, "they did not move together");
            const corner = await one.locator(".o_sign_oca_resize").boundingBox();
            await page.mouse.move(corner.x + 7, corner.y + 7);
            await page.mouse.down();
            await page.mouse.move(corner.x + 67, corner.y + 37, {steps: 6});
            await page.mouse.up();
            await settled();
            await shot(page, "editor-moved");
            const larger = (await items(request)).find((item) => item.id === first.id);
            check(larger.width > first.width + 3 && larger.height > first.height + 1, "not larger");
            const shown = await one.boundingBox();
            check(Math.abs((shown.width / box.width) * 100 - larger.width) < 0.6, "kept at another size than shown");
            await page.keyboard.press("Escape");
            await sheet.click({button: "right", position: {x: 300, y: 600}});
            await shot(page, "editor-menu");
            await page.keyboard.press("Escape");
            await odoo.call("sign.oca.request", "action_send", [[request]]);
            await signByHttp(await link(odoo, signer));
            await download(await link(odoo, signer));
        })
    );
    await browser.close();
    report.end();
})().catch((error) => {
    console.log("FAIL", error);
    process.exit(1);
});
