// Read-only browser example. Run: node browser-backend.mjs
// Bind loopback; production needs real authentication/authorization, TLS, CSRF,
// quotas and a durable job journal if generation routes are added.
import { createServer } from "node:http";
import { Client } from "./client.mjs";
import { once } from "node:events";

const client = new Client();
const port = Number(process.env.MUSE_BACKEND_PORT || 18712);
if (!Number.isInteger(port) || port < 1024 || port > 65535) throw Error("Invalid MUSE_BACKEND_PORT");
const origin = "http://127.0.0.1:" + port;
const html = '<!doctype html><meta charset=utf-8><title>MuseRouter capability check</title>' +
  '<h1>Kiểm tra MuseRouter (không tạo media)</h1><button id="models">Xem model</button>' +
  '<label for="body"> JSON V2: </label><textarea id="body" rows="8" cols="60"></textarea>' +
  '<button id="check">Kiểm tra tổ hợp</button><pre id="out"></pre><script src="/app.js"></script>';
const js = 'const out = document.querySelector("#out");async function run(path,opts){try{' +
  'const r=await fetch(path,{...opts,redirect:"error",cache:"no-store"});out.textContent=JSON.stringify(await r.json(),null,2);' +
  '}catch{out.textContent="Không kiểm tra được";}}document.querySelector("#models").onclick=()=>run("/api/models");' +
  'document.querySelector("#check").onclick=()=>run("/api/preflight",{method:"POST",headers:{"Content-Type":"application/json"},' +
  'body:document.querySelector("#body").value});';

const server = createServer(async (req,res) => {
  const send = (code, type, data) => {
    res.writeHead(code,{"Content-Type":type,"Cache-Control":"no-store","X-Content-Type-Options":"nosniff",
      "Content-Security-Policy":"default-src 'none'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'none'",
      "Referrer-Policy":"no-referrer"});
    res.end(data);
  };
  const json = (obj, status=200) => send(status, "application/json; charset=utf-8",JSON.stringify(obj));
  // No wildcard CORS, protection against browser cross-site requests/Host rebinding.
  if (req.headers.host !== "127.0.0.1:" + port || (req.headers.origin && req.headers.origin !== origin)) return json({error:"forbidden"},403);
  try {
    if (req.url === "/" && req.method === "GET") return send(200,"text/html; charset=utf-8",html);
    if (req.url === "/app.js" && req.method === "GET") return send(200,"text/javascript; charset=utf-8",js);
    if (req.url === "/api/models" && req.method === "GET") {
      const m = await client.call("/models");
      return json({data:m.data.map(x=>({id:x.id,kind:x.kind,available:x.available,verification:x.verification}))});
    }
    if (req.url === "/api/preflight" && req.method === "POST") {
      if (req.headers.origin !== origin || req.headers["content-type"] !== "application/json") return json({error:"forbidden"},403);
      let len=0;
      const chunks=[];
      for await (const chunk of req) {
        len += chunk.length;
        if (len > 1024*1024) { json({error:"body_too_large"},413); return; }
        chunks.push(chunk);
      }
      const body=JSON.parse(Buffer.concat(chunks));
      if (!["muse-image-2.0","muse-video-2.0"].includes(body?.model)) return json({error:"invalid_model"},400);
      const p=await client.call("/media/preflight",JSON.stringify(body));
      return json(Object.fromEntries(["model","available","reason","verification","retry_after_seconds","checked_at","requested_duration","duration_source"].map(k=>[k,p[k]])));
    }
    return json({error:"not_found"},404);
  } catch { return json({error:"check_failed"},502); } // never proxy upstream headers or cookies
});
server.listen(port,"127.0.0.1");
await once(server,"listening");
console.log(origin);
