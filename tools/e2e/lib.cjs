// What every scenario needs: an Odoo client, PDFs made here, and a signer with a browser.
const {execFileSync} = require("child_process");
const fs = require("fs");
const os = require("os");
const path = require("path");
const {chromium} = require("playwright");

const URL_BASE = process.env.ODOO_URL || "http://127.0.0.1:8069";

class Odoo {
    constructor(login) {
        this.login = login;
    }
    async post(route, params) {
        const response = await fetch(URL_BASE + route, {
            method: "POST",
            headers: {"Content-Type": "application/json", Cookie: this.cookie || ""},
            body: JSON.stringify({jsonrpc: "2.0", method: "call", params}),
        });
        const cookie = (response.headers.getSetCookie() || []).find((c) =>
            c.startsWith("session_id=")
        );
        if (cookie) this.cookie = cookie.split(";")[0];
        const answer = await response.json();
        if (answer.error) {
            const data = answer.error.data || {};
            throw new Error(`${data.name}: ${data.message}`);
        }
        return answer.result;
    }
    async connect() {
        const db = process.env.ODOO_DB;
        await this.post("/web/session/authenticate", {
            db,
            login: this.login,
            password: this.login,
        });
        return this;
    }
    call(model, method, args = [], kwargs = {}) {
        return this.post(`/web/dataset/call_kw/${model}/${method}`, {
            model,
            method,
            args,
            kwargs,
        });
    }
    async create(model, vals) {
        const [id] = await this.call(model, "create", [[vals]]);
        return id;
    }
    async read(model, id, fields) {
        return (await this.call(model, "read", [[id], fields]))[0];
    }
    search(model, domain, fields, kwargs = {}) {
        return this.call(model, "search_read", [domain, fields], kwargs);
    }
}

/** A PDF written by hand, so a page can have any size, rotation, origin or form field. */
function makePdf(pages) {
    const objects = [];
    const add = (body) => objects.push(body);
    add("");
    add("");
    add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>");
    const kids = [];
    const widgets = [];
    pages.forEach((page, number) => {
        const {w = 595, h = 842, rotate = 0, x = 0, y = 0, crop, form} = page;
        const text = `BT /F1 18 Tf ${x + 40} ${y + h / 2} Td (Page ${number + 1}) Tj ET`;
        add(`<< /Length ${text.length} >>\nstream\n${text}\nendstream`);
        const content = objects.length;
        const annots = [];
        if (form) {
            const look = "/Tx BMC BT /F1 12 Tf 2 6 Td (Filled before) Tj ET EMC";
            add(
                `<< /Type /XObject /Subtype /Form /BBox [0 0 200 20] /Resources << /Font << /F1 3 0 R >> >> /Length ${look.length} >>\nstream\n${look}\nendstream`
            );
            const appearance = objects.length;
            add(
                `<< /Type /Annot /Subtype /Widget /FT /Tx /T (town) /V (Filled before) /DA (/F1 12 Tf 0 g) /F 4 /Rect [100 600 300 620] /AP << /N ${appearance} 0 R >> >>`
            );
            annots.push(`${objects.length} 0 R`);
            widgets.push(`${objects.length} 0 R`);
        }
        add(
            `<< /Type /Page /Parent 2 0 R /MediaBox [${x} ${y} ${x + w} ${y + h}]` +
                (crop ? ` /CropBox [${crop.join(" ")}]` : "") +
                ` /Rotate ${rotate} /Contents ${content} 0 R /Annots [${annots.join(" ")}]` +
                " /Resources << /Font << /F1 3 0 R >> >> >>"
        );
        kids.push(`${objects.length} 0 R`);
    });
    objects[0] =
        "<< /Type /Catalog /Pages 2 0 R" +
        (widgets.length
            ? ` /AcroForm << /Fields [${widgets.join(" ")}] /DR << /Font << /F1 3 0 R >> >> >>`
            : "") +
        " >>";
    objects[1] = `<< /Type /Pages /Kids [${kids.join(" ")}] /Count ${kids.length} >>`;
    let out = "%PDF-1.7\n";
    const offsets = objects.map((body, i) => {
        const at = out.length;
        out += `${i + 1} 0 obj\n${body}\nendobj\n`;
        return at;
    });
    const xref = out.length;
    out += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
    out += offsets.map((o) => `${String(o).padStart(10, "0")} 00000 n \n`).join("");
    out += `trailer << /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
    return Buffer.from(out, "latin1");
}

let count = 0;
async function person(odoo, name, extra = {}) {
    count += 1;
    const email = `e2e.${process.pid}.${count}@example.com`;
    const id = await odoo.create("res.partner", {name, email, ...extra});
    return {id, name, email};
}

/** Send a PDF the way the wizard does. Returns the request and the link of each signer. */
async function send(odoo, partners, options = {}) {
    const {pdf = makePdf([{}]), record, ...vals} = options;
    const context = record
        ? {active_model: record[0], active_id: record[1]}
        : {pan_sign_no_record: true};
    const [wizard] = await odoo.call(
        "pan.sign.send",
        "create",
        [
            [
                {
                    name: `Contract ${++count}`,
                    source: "upload",
                    upload: pdf.toString("base64"),
                    upload_name: "contract.pdf",
                    signer_ids: [[5]].concat(
                        partners.map((p, i) => [0, 0, {partner_id: p.id, sequence: i}])
                    ),
                    ...vals,
                },
            ],
        ],
        {context}
    );
    await odoo.call("pan.sign.send", "action_send", [[wizard]], {context});
    const [request] = await odoo.search("sign.oca.request", [], ["name"], {
        order: "id desc",
        limit: 1,
    });
    return request.id;
}

/** The link in the last mail to a person, or false: read where only the mail has it. */
async function link(odoo, partner) {
    const mails = await odoo.search(
        "mail.mail",
        [["recipient_ids", "in", [partner.id]]],
        ["body_html"],
        {order: "id desc"}
    );
    for (const mail of mails) {
        const found = /\/sign_oca\/document\/\d+\/[0-9a-f-]{36}/.exec(mail.body_html);
        if (found) return URL_BASE + found[0];
    }
    return false;
}

const signFrame = (page) => page.frameLocator("iframe").first();

async function open(page, url) {
    await page.goto(url);
    await signFrame(page).locator(".o_sign_oca_ready").waitFor({state: "attached", timeout: 60000});
}

/** Fill in the signature: the dialog of Odoo, by typing (auto) or by drawing. */
async function fillSignature(page, how = "auto", index = 0) {
    const field = signFrame(page).locator(".o_sign_oca_field", {
        has: page.frameLocator("iframe").first().locator("img, div:not([class])"),
    });
    await field.nth(index).scrollIntoViewIfNeeded();
    await field.nth(index).locator("> div:not([class]), > img").first().click();
    const dialog = page.locator(".modal");
    await dialog.waitFor();
    if (how === "draw") {
        await dialog.getByText("Draw", {exact: true}).click();
        const box = await dialog.locator("canvas").boundingBox();
        await page.mouse.move(box.x + box.width * 0.2, box.y + box.height * 0.7);
        await page.mouse.down();
        await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.2, {steps: 8});
        await page.mouse.move(box.x + box.width * 0.8, box.y + box.height * 0.7, {steps: 8});
        await page.mouse.up();
    }
    const adopt = dialog.locator(".modal-footer .btn-primary");
    await page.waitForTimeout(400);
    await adopt.click();
    await dialog.waitFor({state: "detached"});
}

async function sign(page, url, how) {
    await open(page, url);
    await fillSignature(page, how);
    await page.locator("#sign_oca_button").click();
    await page.locator(".o_pan_sign_page h2").waitFor({timeout: 30000});
}

/** The pages of a PDF as pictures, drawn by poppler: another program than ours. */
function render(pdf, dpi = 50) {
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pan-sign-"));
    try {
        fs.writeFileSync(path.join(dir, "in.pdf"), pdf);
        execFileSync("pdftoppm", ["-r", String(dpi), "-cropbox", path.join(dir, "in.pdf"), path.join(dir, "p")]);
        return fs
            .readdirSync(dir)
            .filter((f) => f.endsWith(".ppm"))
            .sort()
            .map((f) => readPpm(fs.readFileSync(path.join(dir, f))));
    } finally {
        fs.rmSync(dir, {recursive: true});
    }
}

function readPpm(buffer) {
    const [, w, h] = /^P6\s+(\d+)\s+(\d+)\s+255\s/.exec(buffer.toString("latin1", 0, 40)).map(Number);
    return {w, h, data: buffer.subarray(buffer.length - w * h * 3)};
}

/** Where the ink matches, in percent of the page: [left, top, right, bottom]. */
function inkBox(image, matches) {
    let box = null;
    for (let y = 0; y < image.h; y++) {
        for (let x = 0; x < image.w; x++) {
            const i = (y * image.w + x) * 3;
            if (matches(image.data[i], image.data[i + 1], image.data[i + 2])) {
                box = box || [x, y, x, y];
                box = [Math.min(box[0], x), Math.min(box[1], y), Math.max(box[2], x), Math.max(box[3], y)];
            }
        }
    }
    return box && [(box[0] / image.w) * 100, (box[1] / image.h) * 100, ((box[2] + 1) / image.w) * 100, ((box[3] + 1) / image.h) * 100];
}

/** The ink in a part of the page, in percent of the page, or null. */
function inkIn(image, [left, top, right, bottom], matches) {
    const at = (x, y) => {
        const px = (x / image.w) * 100;
        const py = (y / image.h) * 100;
        return px >= left && px <= right && py >= top && py <= bottom;
    };
    let box = null;
    let count = 0;
    for (let y = 0; y < image.h; y++) {
        for (let x = 0; x < image.w; x++) {
            const i = (y * image.w + x) * 3;
            if (at(x, y) && matches(image.data[i], image.data[i + 1], image.data[i + 2])) {
                box = box || [x, y, x, y];
                box = [Math.min(box[0], x), Math.min(box[1], y), Math.max(box[2], x), Math.max(box[3], y)];
                count += 1;
            }
        }
    }
    return box && {box: [(box[0] / image.w) * 100, (box[1] / image.h) * 100, ((box[2] + 1) / image.w) * 100, ((box[3] + 1) / image.h) * 100], count};
}

class Report {
    constructor() {
        this.failed = 0;
        this.passed = 0;
        this.only = process.argv.slice(2);
    }
    async scenario(id, title, run) {
        if (this.only.length && !this.only.includes(id)) return;
        try {
            await run();
            this.passed += 1;
            console.log(`PASS ${id} ${title}`);
        } catch (error) {
            this.failed += 1;
            console.log(`FAIL ${id} ${title}: ${String(error.message || error).split("\n").slice(0, 3).join(" ").slice(0, 400)}`);
        }
    }
    end() {
        console.log(`${this.passed} passed, ${this.failed} failed`);
        process.exitCode = this.failed || !this.passed ? 1 : 0;
    }
}

function check(ok, message) {
    if (!ok) throw new Error(message);
}

module.exports = {URL_BASE, Odoo, Report, chromium, check, fillSignature, inkBox, inkIn, link, makePdf, open, person, render, send, sign, signFrame};

/** A PNG with a red top left quarter and blue for the rest: shows place and direction. */
function marker(w = 60, h = 20) {
    const zlib = require("zlib");
    const rows = [];
    for (let y = 0; y < h; y++) {
        const row = [0];
        for (let x = 0; x < w; x++) {
            row.push(...(x < w / 2 && y < h / 2 ? [230, 0, 0] : [0, 0, 120]));
        }
        rows.push(Buffer.from(row));
    }
    const chunk = (type, data) => {
        const body = Buffer.concat([Buffer.from(type), data]);
        const size = Buffer.alloc(4);
        size.writeUInt32BE(data.length);
        const crc = Buffer.alloc(4);
        crc.writeUInt32BE(zlib.crc32(body));
        return Buffer.concat([size, body, crc]);
    };
    const head = Buffer.alloc(13);
    head.writeUInt32BE(w, 0);
    head.writeUInt32BE(h, 4);
    head.set([8, 2, 0, 0, 0], 8);
    const png = Buffer.concat([
        Buffer.from([0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10]),
        chunk("IHDR", head),
        chunk("IDAT", zlib.deflateSync(Buffer.concat(rows))),
        chunk("IEND", Buffer.alloc(0)),
    ]);
    return "data:image/png;base64," + png.toString("base64");
}

/** Sign without a browser: what the page of the signer sends. */
async function signByHttp(url, values = {}) {
    const [, signer, token] = /document\/(\d+)\/([0-9a-f-]+)/.exec(url);
    const visitor = new Odoo("");
    const info = await visitor.post(`/sign_oca/info/${signer}/${token}`, {});
    for (const item of Object.values(info.items)) {
        if (item.role_id !== info.role_id) continue;
        item.value =
            values[item.field_type] ??
            {
                signature: marker(),
                text: "Typed text",
                check: true,
                pan_initial: marker(40, 20),
                pan_radio: !Object.values(info.items).some((other) => other.pan_group === item.pan_group && other.value),
                pan_selection: (item.pan_options || [])[0],
                pan_stamp: "Example Works\nMain Street 1",
                pan_strikethrough: true,
                pan_textarea: "First line\nSecond line",
            }[item.field_type];
    }
    return visitor.post(`/sign_oca/sign/${signer}/${token}`, {items: info.items});
}

/** The file a signer downloads by the link. */
async function download(url) {
    const response = await fetch(url.replace("/sign_oca/document/", "/pan_sign/signed/"));
    if (!response.ok) throw new Error(`Download: ${response.status}`);
    return Buffer.from(await response.arrayBuffer());
}

Object.assign(module.exports, {download, marker, signByHttp});
