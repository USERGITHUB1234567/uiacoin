import base64, hashlib, json, multiprocessing as mp, os, struct, sys, time, urllib.request

# ====== CAU HINH ======
RPC_URL = "http://127.0.0.1:29332/"
RPC_USER = "uiauser"
RPC_PASS = "matkhau_uia_123"
WALLET_NAME = "vi_uia"
DEFAULT_THREADS = max(1, (os.cpu_count() or 2) - 1)  # K43SD: mac dinh 3/4 luong cho muot may
# ======================

def rpc(method, params=None, path=""):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or []}).encode()
    auth = base64.b64encode(f"{RPC_USER}:{RPC_PASS}".encode()).decode()
    req = urllib.request.Request(
        RPC_URL + path,
        data=payload,
        headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        r = json.loads(resp.read().decode())
    if r.get("error"):
        raise RuntimeError(r["error"])
    return r["result"]

def varint(n):
    if n < 0xfd: return bytes([n])
    if n <= 0xffff: return b"\xfd" + struct.pack("<H", n)
    if n <= 0xffffffff: return b"\xfe" + struct.pack("<I", n)
    return b"\xff" + struct.pack("<Q", n)

def bip34_height(h):
    if h == 0: return b"\x00"
    if 1 <= h <= 16: return bytes([0x50 + h])
    b = bytearray()
    v = h
    while v > 0:
        b.append(v & 0xff)
        v >>= 8
    if b[-1] & 0x80:
        b.append(0)
    return bytes([len(b)]) + bytes(b)

def dsha256(b):
    return hashlib.sha256(hashlib.sha256(b).digest()).digest()

def merkle_root(txids):
    if len(txids) == 1:
        return txids[0]
    cur = list(txids)
    while len(cur) > 1:
        if len(cur) % 2 == 1:
            cur.append(cur[-1])
        cur = [dsha256(cur[i] + cur[i + 1]) for i in range(0, len(cur), 2)]
    return cur[0]

def bits_to_target(bits_hex):
    c = int(bits_hex, 16)
    exp = c >> 24
    mant = c & 0xffffff
    return mant << (8 * (exp - 3))

def build_work(tmpl, spk, extra_nonce):
    height = tmpl["height"]
    tag = b"UiaCoin CPU"
    script_sig = bip34_height(height) + b"\x08" + struct.pack("<Q", extra_nonce) + bytes([len(tag)]) + tag
    witness_comm = tmpl.get("default_witness_commitment")

    outs = [struct.pack("<Q", tmpl["coinbasevalue"]) + varint(len(spk)) + spk]
    if witness_comm:
        wc = bytes.fromhex(witness_comm)
        outs.append(struct.pack("<Q", 0) + varint(len(wc)) + wc)

    tx_body = (
        struct.pack("<I", 2)
        + b"\x01" + b"\x00" * 32 + b"\xff\xff\xff\xff"
        + varint(len(script_sig)) + script_sig
        + b"\xfe\xff\xff\xff"
        + varint(len(outs)) + b"".join(outs)
    )
    tx_nonwit = tx_body + struct.pack("<I", 0)
    if witness_comm:
        tx_wit = tx_body[:4] + b"\x00\x01" + tx_body[4:] + b"\x01\x20" + b"\x00" * 32 + struct.pack("<I", 0)
    else:
        tx_wit = tx_nonwit

    txids = [dsha256(tx_nonwit)] + [bytes.fromhex(t["txid"])[::-1] for t in tmpl["transactions"]]
    mroot = merkle_root(txids)
    ntime = max(int(time.time()), tmpl["mintime"])
    bits_u32 = int(tmpl["bits"], 16)
    hdr76 = struct.pack("<I32s32sII", tmpl["version"], bytes.fromhex(tmpl["previousblockhash"])[::-1], mroot, ntime, bits_u32)
    raw_txs = tx_wit + b"".join(bytes.fromhex(t["data"]) for t in tmpl["transactions"])
    target = bits_to_target(tmpl["bits"])
    return hdr76, target, raw_txs, len(txids)

def worker(hdr76, target, start_nonce, stride, stop_ev, result_q, counter):
    sha256 = hashlib.sha256
    pack_into = struct.pack_into
    buf = bytearray(hdr76 + b"\x00\x00\x00\x00")
    t31 = (target >> 248) & 0xff
    nonce = start_nonce
    local = 0
    while nonce < 0x100000000:
        if local == 0 and stop_ev.is_set():
            return
        pack_into("<I", buf, 76, nonce)
        digest = sha256(sha256(buf).digest()).digest()
        if digest[31] <= t31 and int.from_bytes(digest, "little") <= target:
            stop_ev.set()
            result_q.put((nonce, bytes(buf)))
            with counter.get_lock():
                counter.value += local + 1
            return
        nonce += stride
        local += 1
        if local >= 50000:
            with counter.get_lock():
                counter.value += local
            local = 0
    if local:
        with counter.get_lock():
            counter.value += local

def main():
    threads = int(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_THREADS
    if len(sys.argv) > 2:
        miner_addr = sys.argv[2]
    else:
        miner_addr = rpc("getnewaddress", [], path=f"wallet/{WALLET_NAME}")

    spk = bytes.fromhex(rpc("validateaddress", [miner_addr])["scriptPubKey"])
    print(f"Bat dau dao CPU voi {threads} luong | Dia chi nhan thuong: {miner_addr}")
    print("Nhan Ctrl+C de dung.\n")

    extra_nonce = 0
    try:
        while True:
            tmpl = rpc("getblocktemplate", [{"rules": ["segwit"]}])
            prev_hash = tmpl["previousblockhash"]
            height = tmpl["height"]
            hdr76, target, raw_txs, ntx = build_work(tmpl, spk, extra_nonce)

            stop_ev = mp.Event()
            result_q = mp.Queue()
            counter = mp.Value("Q", 0)
            procs = [
                mp.Process(target=worker, args=(hdr76, target, i, threads, stop_ev, result_q, counter))
                for i in range(threads)
            ]
            t_start = time.time()
            t_check = t_start
            for p in procs:
                p.start()

            found = None
            while any(p.is_alive() for p in procs):
                try:
                    found = result_q.get(timeout=0.5)
                    break
                except Exception:
                    pass
                now = time.time()
                if now - t_check >= 3.0:
                    elapsed = max(now - t_start, 0.001)
                    with counter.get_lock():
                        total = counter.value
                    print(f"Height #{height} | Toc do: {total / elapsed / 1e6:.2f} MH/s | Da thu: {total / 1e6:.1f}M nonce   ", end="\r", flush=True)
                    if rpc("getbestblockhash") != prev_hash:
                        print(f"\nCo may khac dao truoc block #{height}, chuyen sang block moi...", flush=True)
                        stop_ev.set()
                        break
                    t_check = now

            stop_ev.set()
            for p in procs:
                p.join(timeout=2)
                if p.is_alive():
                    p.terminate()

            if found is None and not result_q.empty():
                found = result_q.get()

            if found is not None:
                win_nonce, full_hdr = found
                bhash = dsha256(full_hdr)[::-1].hex()
                block_hex = (full_hdr + varint(ntx) + raw_txs).hex()
                res = rpc("submitblock", [block_hex])
                elapsed = time.time() - t_start
                with counter.get_lock():
                    total = counter.value
                print(f"\n[BLOCK #{height}] TRUNG ROI! nonce={win_nonce} | {elapsed:.1f}s | {total/max(elapsed,0.001)/1e6:.2f} MH/s | hash={bhash} | submit={res or 'OK'}", flush=True)

            extra_nonce += 1
    except KeyboardInterrupt:
        print("\nDa dung dao CPU an toan.")

if __name__ == "__main__":
    main()
