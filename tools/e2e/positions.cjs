// Where a field is on the signer's screen is where it is in the signed PDF, on every page.
const {Odoo, Report, check, chromium, download, inkBox, link, makePdf, open, person, render, send, signByHttp, signFrame} = require("./lib.cjs");

const PAGES = [
    ["A4", {}],
    ["A4 rotated 90", {rotate: 90}],
    ["A4 rotated 180", {rotate: 180}],
    ["A4 rotated 270", {rotate: 270}],
    ["Letter landscape", {w: 792, h: 612}],
    ["A3", {w: 842, h: 1191}],
    ["receipt", {w: 227, h: 700}],
    ["origin not at zero", {x: 100, y: 200}],
    ["origin below zero", {x: -300, y: -400}],
    ["cropped", {crop: [50, 100, 450, 700]}],
    ["cropped and rotated 90", {crop: [50, 100, 450, 700], rotate: 90}],
    ["cropped and rotated 270", {crop: [50, 100, 450, 700], rotate: 270}],
    ["origin not at zero, rotated 180", {x: 100, y: 200, rotate: 180}],
    ["rotated -90", {rotate: -90}],
];
const SIGNATURE = {position_x: 55, position_y: 10, width: 30, height: 8};
const TEXT = {position_x: 10, position_y: 80, width: 40, height: 5};
const near = (a, b) => Math.abs(a - b) <= 1.2;

(async () => {
    const report = new Report();
    const odoo = await new Odoo("admin").connect();
    const browser = await chromium.launch();
    const signer = await person(odoo, "Ann Signer");
    const pdf = makePdf(PAGES.map(([, page]) => page));
    const request = await send(odoo, [signer], {pdf, placement: "manual"});
    const [signature] = await odoo.search("sign.oca.field", [["field_type", "=", "signature"]], ["id"], {limit: 1});
    const [text] = await odoo.search("sign.oca.field", [["field_type", "=", "text"], ["default_value", "=", "name"]], ["id"], {limit: 1});
    for (let page = 1; page <= PAGES.length; page++) {
        await odoo.call("sign.oca.request", "add_item", [[request], {...SIGNATURE, page, field_id: signature.id}]);
        await odoo.call("sign.oca.request", "add_item", [[request], {...TEXT, page, field_id: text.id}]);
    }
    await odoo.call("sign.oca.request", "action_send", [[request]]);
    const url = await link(odoo, signer);

    const page = await browser.newPage();
    await open(page, url);
    // The page as the signer sees it: its size after cropping and turning.
    const shown = await signFrame(page).locator(".page").evaluateAll((all) =>
        all.map((p) => p.clientWidth / p.clientHeight)
    );
    await browser.close();
    await signByHttp(url);
    const images = render(await download(url));

    for (const [i, [name]] of PAGES.entries()) {
        const image = images[i];
        await report.scenario(`P${String(i + 1).padStart(2, "0")}`, `Signature and text sit in their field: ${name}`, async () => {
            check(Math.abs(image.w / image.h - shown[i]) < 0.03, `the page has another shape (${image.w}x${image.h})`);
            const all = inkBox(image, (r, g, b) => Math.max(r, b) - g > 60);
            check(all, "no signature on the page");
            const want = [55, 10, 85, 18];
            check(all.every((v, k) => near(v, want[k])), `signature at ${all.map((v) => v.toFixed(1))}, wanted ${want}`);
            const red = inkBox(image, (r, g, b) => r - g > 60 && r - b > 60);
            check(near(red[0], 55) && near(red[1], 10) && near(red[2], 70) && near(red[3], 14), `signature is turned: ${red.map((v) => v.toFixed(1))}`);
            const typed = inkInside(image, [9, 79.5, 51, 85.5]);
            check(typed, "no text in its field");
            check(typed.w > typed.h * 2, `text is turned: ${typed.w} by ${typed.h}`);
        });
    }
    report.end();
})().catch((error) => {
    console.log("FAIL", error);
    process.exit(1);
});

function inkInside(image, [left, top, right, bottom]) {
    const x0 = Math.floor((left * image.w) / 100);
    const x1 = Math.ceil((right * image.w) / 100);
    const y0 = Math.floor((top * image.h) / 100);
    const y1 = Math.ceil((bottom * image.h) / 100);
    const data = Buffer.alloc((x1 - x0) * (y1 - y0) * 3);
    for (let y = y0; y < y1; y++) {
        image.data.copy(data, (y - y0) * (x1 - x0) * 3, (y * image.w + x0) * 3, (y * image.w + x1) * 3);
    }
    const ink = inkBox({w: x1 - x0, h: y1 - y0, data}, (r, g, b) => r + g + b < 500);
    return ink && {w: ((ink[2] - ink[0]) * (x1 - x0)) / 100, h: ((ink[3] - ink[1]) * (y1 - y0)) / 100};
}
