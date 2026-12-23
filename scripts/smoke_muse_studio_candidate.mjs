import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, realpath } from "node:fs/promises";
import { createServer } from "node:net";
import { dirname, isAbsolute, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const cli = fileURLToPath(new URL("../studio/infinite_canvas/apps/cli/", import.meta.url));
const cache = await realpath(join(cli, "node_modules", ".cache"));
const candidate = await realpath(process.argv[2]);
const relativeCandidate = relative(cache, candidate);
assert.match(relativeCandidate, /^dot-muse-studio-[a-f0-9]{32}$/);
assert(!isAbsolute(relativeCandidate));
const entry = await realpath(join(candidate, "dist", "index.js"));
assert.equal(dirname(dirname(entry)), candidate);
const data = await mkdtemp(join(candidate, "smoke-data-"));

async function reservePort() {
    const socket = createServer();
    await new Promise((resolve, reject) => socket.once("error", reject).listen(0, "127.0.0.1", resolve));
    const { port } = socket.address();
    await new Promise((resolve, reject) => socket.close(error => error ? reject(error) : resolve()));
    return port;
}

async function withCandidate(fn) {
    const port = await reservePort();
    const base = `http://127.0.0.1:${port}`;
    const child = spawn(process.execPath, [entry, "serve", "--data-dir", data, "--port", String(port), "--skip-plugins"], {
        cwd: candidate, windowsHide: true, stdio: ["ignore", "pipe", "pipe"],
        env: { ...process.env, MUSE_STUDIO_PREVIEW: "1", INFINITE_CANVAS_DESKTOP_HOST: "0" },
    });
    const exited = new Promise(resolve => child.once("exit", resolve));
    child.stderr.resume();
    const read = (path, options) => fetch(`${base}${path}`, {
        redirect: "error", signal: AbortSignal.timeout(4000), ...options,
    });
    try {
        await new Promise((resolve, reject) => {
            const timer = setTimeout(() => reject(new Error("Candidate did not report the expected URL")), 12000);
            timer.unref();
            child.once("error", reject);
            child.once("exit", code => reject(new Error(`Candidate exited before ready (${code})`)));
            let stdout = "";
            child.stdout.on("data", chunk => {
                stdout = (stdout + chunk).slice(-4096);
                if (stdout.includes(base)) {
                    clearTimeout(timer);
                    resolve();
                }
            });
        });
        // The candidate prints its own URL only after taking the port and
        // writing the URL inside the disposable workspace.
        const config = await read("/config");
        assert(config.ok);
        assert.equal((await config.json()).url, base);
        assert((await read("/health")).ok);
        assert((await read("/swarm")).ok);
        await fn(read);
    } finally {
        if (child.pid && child.exitCode === null && child.signalCode === null) child.kill();
        if (child.pid) await exited;
    }
}

const projectId = "dot-candidate-canvas";
const endpoint = `/api/storage/projects/${projectId}`;
const title = "Offline candidate fixture";
const now = new Date().toISOString();
await withCandidate(async read => {
    const response = await read(endpoint, {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clientId: "dot-smoke", value: {
            schemaVersion: 1, id: projectId, title, nodes: [], connections: [], viewport: { x: 0, y: 0, k: 1 },
            backgroundMode: "lines", showImageInfo: false, chatSessions: [], activeChatId: null,
            createdAt: now, updatedAt: now,
        } }),
    });
    assert.equal(response.status, 200, "Candidate must save the isolated project");
    assert.equal((await response.json()).value.title, title);
});
await withCandidate(async read => {
    const response = await read(endpoint);
    assert.equal(response.status, 200, "Candidate must reopen the project after restart");
    assert.equal((await response.json()).value.title, title);
});
console.log("Offline Studio smoke passed: health, Swarm shell, save and reopen an isolated canvas after restart.");
