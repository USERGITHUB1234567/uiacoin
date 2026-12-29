import atexit, base64, collections, datetime, json, os, signal, subprocess, sys, threading, time, urllib.request, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path("/mnt/hdd/uia_nodes/node1")
CONF_FILE = DATA_DIR / "uiacoin.conf"
CONTACTS_FILE = BASE_DIR / "contacts.json"
BITCOIND_BIN = BASE_DIR / "build" / "bin" / "bitcoind"
MINER_SCRIPT = BASE_DIR / "uia_cpu_miner.py"
WALLET_NAME = "vi_uia"
APP_HOST = "127.0.0.1"
APP_PORT = 8088
CPU_COUNT = os.cpu_count() or 4

def read_conf():
    cfg = {"rpcuser": "uiauser", "rpcpassword": "", "rpcport": "29332"}
    if CONF_FILE.exists():
        for line in CONF_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            k, v = k.strip(), v.strip()
            if k in cfg:
                cfg[k] = v
    return cfg

CONF = read_conf()
RPC_URL = f"http://127.0.0.1:{CONF['rpcport']}/"

def rpc(method, params=None, path="", timeout=10):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params if params is not None else []}).encode()
    auth = base64.b64encode(f"{CONF['rpcuser']}:{CONF['rpcpassword']}".encode()).decode()
    req = urllib.request.Request(
        RPC_URL + path,
        data=payload,
        headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        r = json.loads(resp.read().decode())
    if r.get("error"):
        raise RuntimeError(r["error"].get("message", str(r["error"])))
    return r["result"]

def load_contacts():
    if not CONTACTS_FILE.exists():
        default = {
            "PC": "uia1q70q0pc580yx65032549z2qlc4ywhn4h08jf97h",
            "K43SD": "uia1q9p4y9rc57gxl4taqy3pwmsdl3zapqdzwtx2mla",
        }
        CONTACTS_FILE.write_text(json.dumps(default, indent=2, ensure_ascii=False), encoding="utf-8")
        return default
    try:
        return json.loads(CONTACTS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}

def save_contacts(contacts):
    CONTACTS_FILE.write_text(json.dumps(contacts, indent=2, ensure_ascii=False), encoding="utf-8")

def ensure_node_and_wallet():
    try:
        rpc("getblockcount", timeout=2)
    except Exception:
        if BITCOIND_BIN.exists():
            subprocess.Popen(
                [str(BITCOIND_BIN), f"-datadir={DATA_DIR}", "-daemon", "-maxtipage=315360000", "-fallbackfee=0.0001"],
                cwd=str(BASE_DIR),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(30):
                time.sleep(0.5)
                try:
                    rpc("getblockcount", timeout=2)
                    break
                except Exception:
                    pass
    try:
        wallets = rpc("listwallets", timeout=3)
        if WALLET_NAME not in wallets:
            try:
                rpc("loadwallet", [WALLET_NAME, True], timeout=5)
            except Exception:
                rpc("createwallet", [WALLET_NAME], timeout=5)
    except Exception:
        pass

class MinerManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.threads = 3
        self.logs = collections.deque(maxlen=25)
        self.live_line = ""

    def is_running(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self, threads=3, addr=""):
        with self.lock:
            if self.is_running():
                return True, "Miner đang chạy rồi."
            if not MINER_SCRIPT.exists():
                return False, "Không tìm thấy file uia_cpu_miner.py"
            t_num = max(1, min(CPU_COUNT, int(threads or 3)))
            self.threads = t_num
            cmd = [sys.executable, "-u", str(MINER_SCRIPT), str(t_num)]
            if addr:
                cmd.append(addr)
            self.logs.clear()
            self.live_line = f"Đang khởi động đào CPU ({t_num} luồng)..."
            self.proc = subprocess.Popen(
                cmd,
                cwd=str(BASE_DIR),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                bufsize=0,
                start_new_session=True,
            )
            threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
            return True, f"Đã bật đào CPU ({t_num} luồng)."

    def _reader(self, proc):
        buf = bytearray()
        while True:
            ch = proc.stdout.read(1)
            if not ch:
                break
            if ch == b"\r":
                line = buf.decode("utf-8", errors="ignore").strip()
                if line:
                    self.live_line = line
                buf.clear()
            elif ch == b"\n":
                line = buf.decode("utf-8", errors="ignore").strip()
                if line:
                    self.logs.append(line)
                    self.live_line = ""
                buf.clear()
            else:
                buf.extend(ch)
        if buf:
            self.logs.append(buf.decode("utf-8", errors="ignore").strip())
        self.live_line = ""

    def stop(self):
        with self.lock:
            if not self.is_running():
                self.proc = None
                return True, "Miner đang tắt."
            p = self.proc
            try:
                pgid = os.getpgid(p.pid)
                os.killpg(pgid, signal.SIGINT)
                p.wait(timeout=4)
            except Exception:
                try:
                    os.killpg(os.getpgid(p.pid), signal.SIGKILL)
                except Exception:
                    pass
            self.proc = None
            self.live_line = ""
            self.logs.append("Đã dừng đào CPU sạch sẽ.")
            return True, "Đã dừng đào CPU."

    def status(self):
        lines = list(self.logs)
        if self.live_line:
            lines.append(self.live_line)
        return {"running": self.is_running(), "threads": self.threads, "logs": lines[-14:]}

MINER = MinerManager()
atexit.register(MINER.stop)

cached_addr = ""
def get_primary_address(force_new=False):
    global cached_addr
    if not force_new and cached_addr:
        return cached_addr
    if not force_new:
        try:
            recv = rpc("listreceivedbyaddress", [0, True], path=f"wallet/{WALLET_NAME}", timeout=3)
            if recv:
                cached_addr = recv[-1]["address"]
                return cached_addr
        except Exception:
            pass
    cached_addr = rpc("getnewaddress", [], path=f"wallet/{WALLET_NAME}", timeout=5)
    return cached_addr

def get_dashboard_data():
    try:
        chain = rpc("getblockchaininfo", timeout=4)
        net = rpc("getnetworkinfo", timeout=4)
    except Exception as e:
        return {"online": False, "error": str(e), "miner": MINER.status(), "contacts": load_contacts(), "cpuCount": CPU_COUNT}

    bal = {"trusted": 0, "immature": 0, "untrusted_pending": 0}
    txs = []
    addr = ""
    try:
        b = rpc("getbalances", path=f"wallet/{WALLET_NAME}", timeout=4)
        bal = b.get("mine", bal)
        addr = get_primary_address(False)
        raw_txs = rpc("listtransactions", ["*", 12, 0], path=f"wallet/{WALLET_NAME}", timeout=4)
        for tx in reversed(raw_txs):
            txs.append({
                "category": tx.get("category", ""),
                "amount": tx.get("amount", 0),
                "address": tx.get("address", ""),
                "confirmations": tx.get("confirmations", 0),
                "txid": tx.get("txid", ""),
                "time": datetime.datetime.fromtimestamp(tx.get("time", 0)).strftime("%H:%M:%S %d/%m"),
            })
    except Exception:
        pass

    blocks = []
    try:
        h = chain["blocks"]
        for i in range(h, max(-1, h - 8), -1):
            bh = rpc("getblockhash", [i], timeout=3)
            bl = rpc("getblock", [bh, 1], timeout=3)
            blocks.append({
                "height": bl["height"],
                "hash": bl["hash"],
                "nTx": bl["nTx"],
                "nonce": bl["nonce"],
                "bits": bl["bits"],
                "time": datetime.datetime.fromtimestamp(bl["time"]).strftime("%H:%M:%S %d/%m"),
            })
    except Exception:
        pass

    return {
        "online": True,
        "height": chain["blocks"],
        "bestblockhash": chain["bestblockhash"],
        "difficulty": chain["difficulty"],
        "connections": net["connections"],
        "balance": bal,
        "address": addr,
        "txs": txs,
        "blocks": blocks,
        "contacts": load_contacts(),
        "miner": MINER.status(),
        "cpuCount": CPU_COUNT,
    }

HTML = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>UiaCoin App — K43SD</title>
<style>
  :root{--bg:#0d1117;--card:#161b22;--border:#30363d;--text:#e6edf3;--muted:#8b949e;--gold:#f5b041;--green:#3fb950;--red:#f85149;}
  *{box-sizing:border-box;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;}
  body{margin:0;background:var(--bg);color:var(--text);padding:16px;}
  .wrap{max-width:1050px;margin:0 auto;}
  header{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px;margin-bottom:16px;padding-bottom:12px;border-bottom:1px solid var(--border);}
  h1{margin:0;font-size:22px;display:flex;align-items:center;gap:10px;}
  .logo{width:34px;height:34px;border-radius:50%;background:linear-gradient(135deg,#f5b041,#d35400);display:grid;place-items:center;font-weight:800;color:#111;font-size:15px;}
  .pill{padding:5px 11px;border-radius:999px;font-size:12px;font-weight:600;background:#21262d;border:1px solid var(--border);}
  .pill.ok{color:var(--green);border-color:#238636;}
  .pill.off{color:var(--red);border-color:#da3633;}
  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(310px,1fr));gap:14px;margin-bottom:14px;}
  .card{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:16px;}
  .card h2{margin:0 0 12px;font-size:14px;color:var(--muted);text-transform:uppercase;letter-spacing:.5px;}
  .big{font-size:30px;font-weight:800;color:var(--gold);line-height:1.2;}
  .sub{font-size:13px;color:var(--muted);margin-top:6px;display:flex;gap:14px;flex-wrap:wrap;}
  .addr-box{display:flex;gap:8px;align-items:center;margin-top:10px;background:#0d1117;border:1px solid var(--border);border-radius:8px;padding:8px 10px;font-family:monospace;font-size:12px;word-break:break-all;}
  .qr{margin-top:10px;display:flex;align-items:center;gap:12px;}
  .qr img{width:110px;height:110px;border-radius:8px;background:#fff;padding:4px;}
  button{cursor:pointer;border:none;border-radius:8px;padding:9px 14px;font-weight:600;font-size:13px;transition:.15s;}
  button:hover{opacity:.9;}
  .btn-gold{background:var(--gold);color:#111;}
  .btn-green{background:#238636;color:#fff;}
  .btn-red{background:#da3633;color:#fff;}
  .btn-gray{background:#21262d;color:var(--text);border:1px solid var(--border);}
  .row{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px;align-items:center;}
  input,select{width:100%;padding:9px 10px;border-radius:8px;border:1px solid var(--border);background:#0d1117;color:var(--text);font-size:13px;margin-top:6px;}
  label{font-size:12px;color:var(--muted);display:block;margin-top:8px;}
  .logs{background:#090c10;border:1px solid var(--border);border-radius:8px;padding:10px;font-family:monospace;font-size:11.5px;color:#7ee787;height:155px;overflow-y:auto;white-space:pre-wrap;word-break:break-all;margin-top:10px;}
  table{width:100%;border-collapse:collapse;font-size:12.5px;}
  th,td{text-align:left;padding:7px 6px;border-bottom:1px solid #21262d;}
  th{color:var(--muted);font-weight:600;}
  .mono{font-family:monospace;font-size:11.5px;}
  .msg{margin-top:10px;padding:8px 10px;border-radius:8px;font-size:12.5px;display:none;}
  .msg.ok{display:block;background:#12261e;border:1px solid #238636;color:var(--green);word-break:break-all;}
  .msg.err{display:block;background:#2d1517;border:1px solid #da3633;color:var(--red);}
  .pos{color:var(--green);font-weight:600;}
  .neg{color:var(--red);font-weight:600;}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1><span class="logo">U</span> UiaCoin App (Zorin K43SD)</h1>
    <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
      <span id="statusPill" class="pill off">Đang kết nối...</span>
      <span id="heightPill" class="pill">Block #--</span>
      <span id="peerPill" class="pill">Peers: --</span>
      <button class="btn-gray" onclick="shutdownAll()">Tắt Node & App</button>
    </div>
  </header>

  <div class="grid">
    <div class="card">
      <h2>Ví của bạn (vi_uia)</h2>
      <div class="big"><span id="balTrusted">0.00000000</span> UIA</div>
      <div class="sub">
        <span>Chờ chín: <b id="balImmature">0</b> UIA</span>
        <span>Đang xác nhận: <b id="balPending">0</b> UIA</span>
      </div>
      <div class="addr-box"><span id="myAddr" style="flex:1">--</span></div>
      <div class="row">
        <button class="btn-gold" onclick="copyAddr()">Copy địa chỉ</button>
        <button class="btn-gray" onclick="newAddr()">Tạo địa chỉ mới</button>
      </div>
      <div class="qr">
        <img id="qrImg" alt="QR" src="">
        <div style="font-size:12px;color:var(--muted);">Quét mã QR để nhận UIA vào địa chỉ đang hiển thị.</div>
      </div>
    </div>

    <div class="card">
      <h2>Gửi UiaCoin</h2>
      <label>Chọn nhanh từ danh bạ</label>
      <select id="contactSel" onchange="pickContact()">
        <option value="">-- Chọn người nhận --</option>
      </select>
      <label>Hoặc dán địa chỉ nhận (uia1...)</label>
      <input id="sendAddr" placeholder="uia1...">
      <label>Số lượng UIA</label>
      <input id="sendAmt" type="number" step="0.00000001" placeholder="Ví dụ: 10">
      <div class="row">
        <button class="btn-gold" onclick="sendCoin()">Gửi ngay (fee 1 sat/vB)</button>
      </div>
      <div id="sendMsg" class="msg"></div>

      <hr style="border:none;border-top:1px solid var(--border);margin:14px 0;">
      <h2 style="margin-bottom:6px;">Thêm vào danh bạ</h2>
      <div style="display:flex;gap:6px;">
        <input id="cName" placeholder="Tên (vd: MacBook)" style="width:40%;margin-top:0;">
        <input id="cAddr" placeholder="Địa chỉ uia1..." style="flex:1;margin-top:0;">
        <button class="btn-gray" onclick="addContact()">Lưu</button>
      </div>
    </div>

    <div class="card">
      <h2>Thợ đào CPU (K43SD)</h2>
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
        <span id="minerBadge" class="pill off">Đang tắt</span>
        <div style="display:flex;gap:8px;">
          <button class="btn-green" onclick="minerCmd('start')">Bật đào CPU</button>
          <button class="btn-red" onclick="minerCmd('stop')">Dừng</button>
        </div>
      </div>
      <label>Số luồng CPU sử dụng (máy bạn có <span id="cpuMax">4</span> luồng)</label>
      <select id="threadSel">
        <option value="1">1 luồng (rất mát)</option>
        <option value="2">2 luồng (nhẹ nhàng)</option>
        <option value="3" selected>3 luồng (khuyên dùng)</option>
        <option value="4">4 luồng (tối đa)</option>
      </select>
      <label>Địa chỉ nhận thưởng (để trống = ví K43SD)</label>
      <input id="mineAddr" placeholder="Để trống hoặc dán địa chỉ PC để gom thưởng">
      <div id="minerLogs" class="logs">Nhấn "Bật đào CPU" để bắt đầu đào...</div>
    </div>
  </div>

  <div class="grid">
    <div class="card">
      <h2>8 Block mới nhất (Explorer)</h2>
      <table>
        <thead><tr><th>#</th><th>Hash</th><th>Tx</th><th>Nonce</th><th>Giờ</th></tr></thead>
        <tbody id="blocksBody"></tbody>
      </table>
    </div>
    <div class="card">
      <h2>Giao dịch gần đây</h2>
      <table>
        <thead><tr><th>Loại</th><th>Số lượng</th><th>Xác nhận</th><th>Giờ</th></tr></thead>
        <tbody id="txsBody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
let currentAddr = "";
let lastContactsJson = "";

function esc(s){return String(s??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));}

async function refresh(){
  try{
    const r = await fetch("/api/status");
    const d = await r.json();
    const sp = document.getElementById("statusPill");
    if(!d.online){
      sp.textContent = "Node đang khởi động / tắt";
      sp.className = "pill off";
      return;
    }
    sp.textContent = "Online";
    sp.className = "pill ok";
    document.getElementById("cpuMax").textContent = d.cpuCount || 4;
    document.getElementById("heightPill").textContent = "Block #" + d.height;
    document.getElementById("peerPill").textContent = "Peers: " + d.connections;
    document.getElementById("balTrusted").textContent = Number(d.balance.trusted||0).toFixed(8);
    document.getElementById("balImmature").textContent = Number(d.balance.immature||0).toFixed(2);
    document.getElementById("balPending").textContent = Number(d.balance.untrusted_pending||0).toFixed(2);

    if(d.address && d.address !== currentAddr){
      currentAddr = d.address;
      document.getElementById("myAddr").textContent = currentAddr;
      const qr = document.getElementById("qrImg");
      qr.src = "https://api.qrserver.com/v1/create-qr-code/?size=160x160&data=" + encodeURIComponent("uiacoin:" + currentAddr);
      qr.style.display = "block";
      qr.onerror = () => { qr.style.display = "none"; };
    }

    const cj = JSON.stringify(d.contacts||{});
    if(cj !== lastContactsJson){
      lastContactsJson = cj;
      const sel = document.getElementById("contactSel");
      const old = sel.value;
      sel.innerHTML = '<option value="">-- Chọn người nhận --</option>';
      for(const [k,v] of Object.entries(d.contacts||{})){
        const opt = document.createElement("option");
        opt.value = v; opt.textContent = k + " (" + v.slice(0,12) + "...)";
        sel.appendChild(opt);
      }
      sel.value = old;
    }

    const mb = document.getElementById("minerBadge");
    mb.textContent = d.miner.running ? ("Đang đào (" + d.miner.threads + " luồng)") : "Đang tắt";
    mb.className = d.miner.running ? "pill ok" : "pill off";
    if(d.miner.logs && d.miner.logs.length){
      const el = document.getElementById("minerLogs");
      el.textContent = d.miner.logs.join("\n");
      el.scrollTop = el.scrollHeight;
    }

    document.getElementById("blocksBody").innerHTML = (d.blocks||[]).map(b=>
      `<tr><td><b>${b.height}</b></td><td class="mono">${esc(b.hash.slice(0,16))}...</td><td>${b.nTx}</td><td class="mono">${b.nonce}</td><td>${esc(b.time)}</td></tr>`
    ).join("");

    document.getElementById("txsBody").innerHTML = (d.txs||[]).map(t=>{
      const cls = t.amount>=0 ? "pos" : "neg";
      const lbl = {receive:"Nhận",send:"Gửi",generate:"Đào (chín)",immature:"Đào (chờ)"}[t.category] || t.category;
      return `<tr><td>${esc(lbl)}</td><td class="${cls}">${t.amount>0?"+":""}${Number(t.amount).toFixed(4)}</td><td>${t.confirmations}</td><td>${esc(t.time)}</td></tr>`;
    }).join("") || '<tr><td colspan="4" style="color:var(--muted)">Chưa có giao dịch</td></tr>';
  }catch(e){}
}

function pickContact(){
  const v = document.getElementById("contactSel").value;
  if(v) document.getElementById("sendAddr").value = v;
}
function copyAddr(){
  if(currentAddr) navigator.clipboard.writeText(currentAddr);
}
async function newAddr(){
  const r = await fetch("/api/new_address", {method:"POST"});
  const d = await r.json();
  if(d.address){ currentAddr = ""; refresh(); }
}
async function sendCoin(){
  const msg = document.getElementById("sendMsg");
  msg.className = "msg";
  const address = document.getElementById("sendAddr").value.trim();
  const amount = document.getElementById("sendAmt").value.trim();
  const r = await fetch("/api/send", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({address, amount})});
  const d = await r.json();
  if(d.ok){
    msg.className = "msg ok";
    msg.textContent = "Đã gửi thành công! txid: " + d.txid + " (chờ thợ đào xác nhận!)";
    document.getElementById("sendAmt").value = "";
    refresh();
  }else{
    msg.className = "msg err";
    msg.textContent = "Lỗi: " + d.error;
  }
}
async function addContact(){
  const name = document.getElementById("cName").value.trim();
  const address = document.getElementById("cAddr").value.trim();
  if(!name || !address) return;
  await fetch("/api/contact", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({name, address})});
  document.getElementById("cName").value = "";
  document.getElementById("cAddr").value = "";
  lastContactsJson = "";
  refresh();
}
async function minerCmd(act){
  const threads = document.getElementById("threadSel").value;
  const address = document.getElementById("mineAddr").value.trim() || currentAddr;
  await fetch("/api/miner/" + act, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify({threads, address})});
  setTimeout(refresh, 400);
}
async function shutdownAll(){
  if(!confirm("Tắt CPU Miner, Node bitcoind và App UiaCoin?")) return;
  await fetch("/api/shutdown", {method:"POST"});
  document.body.innerHTML = '<div style="padding:40px;text-align:center;color:#e6edf3;font-family:sans-serif"><h2>Đã tắt UiaCoin an toàn!</h2><p>Bạn có thể đóng tab trình duyệt này.</p></div>';
}

refresh();
setInterval(refresh, 3000);
</script>
</body>
</html>
"""

class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self):
        n = int(self.headers.get("Content-Length", "0"))
        if n <= 0:
            return {}
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/?"):
            data = HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/api/status":
            self._json(get_dashboard_data())
        else:
            self._json({"error": "Not found"}, 404)

    def do_POST(self):
        try:
            body = self._read_body()
            if self.path == "/api/new_address":
                self._json({"address": get_primary_address(True)})
            elif self.path == "/api/send":
                addr = str(body.get("address", "")).strip()
                amt = float(body.get("amount", 0))
                if not addr or amt <= 0:
                    return self._json({"ok": False, "error": "Địa chỉ hoặc số lượng không hợp lệ."}, 400)
                txid = rpc("sendtoaddress", {"address": addr, "amount": float(f"{amt:.8f}"), "fee_rate": 1}, path=f"wallet/{WALLET_NAME}", timeout=15)
                self._json({"ok": True, "txid": txid})
            elif self.path == "/api/contact":
                name = str(body.get("name", "")).strip()
                addr = str(body.get("address", "")).strip()
                if name and addr:
                    c = load_contacts()
                    c[name] = addr
                    save_contacts(c)
                self._json({"ok": True})
            elif self.path == "/api/miner/start":
                ok, msg = MINER.start(body.get("threads", 3), str(body.get("address", "")).strip())
                self._json({"ok": ok, "message": msg})
            elif self.path == "/api/miner/stop":
                ok, msg = MINER.stop()
                self._json({"ok": ok, "message": msg})
            elif self.path == "/api/shutdown":
                MINER.stop()
                def _bye():
                    time.sleep(0.3)
                    try: rpc("stop", timeout=3)
                    except Exception: pass
                    os._exit(0)
                threading.Thread(target=_bye, daemon=True).start()
                self._json({"ok": True})
            else:
                self._json({"error": "Not found"}, 404)
        except Exception as e:
            self._json({"ok": False, "error": str(e)}, 500)

if __name__ == "__main__":
    print("Dang khoi dong UiaCoin App (K43SD)...")
    ensure_node_and_wallet()
    url = f"http://{APP_HOST}:{APP_PORT}/"
    print(f"Mo giao dien tai: {url}")
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    srv = ThreadingHTTPServer((APP_HOST, APP_PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        MINER.stop()
        print("\nDa dong UiaCoin App.")
