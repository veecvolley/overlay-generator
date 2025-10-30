#!/usr/bin/env python3
import os, re, json, yaml
import unicodedata, re
import shutil
from pathlib import Path
from typing import Dict, Any, List
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).parent
OVERLAY_DIR = Path(os.getenv("OVERLAY_DIR", BASE_DIR / "overlay"))
SCHEMA_FILE = Path(os.getenv("FIELDS_SCHEMA", BASE_DIR / "fields.yaml"))
APP_PIN = os.getenv("APP_PIN", "")
CLUBS_FILE = Path(os.getenv("CLUBS_FILE", BASE_DIR / "clubs.yaml"))
CLUB_LOGOS_DIR = BASE_DIR / "static" / "clubs"  # là où sont tes logos <id>.png
OVERLAY_DIR.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Overlay Editor — Volley Pro")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

def safe_read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except Exception:
        return ""

def safe_write(path: Path, content: str, mode: int | None = None):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content or "", encoding="utf-8")
    os.replace(tmp, path)  # mv atomique
    if mode is not None:
        os.chmod(path, mode)

class WSManager:
    def __init__(self) -> None:
        self.active: List[WebSocket] = []
    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)
    def disconnect(self, ws: WebSocket):
        if ws in self.active: self.active.remove(ws)
    async def broadcast(self, payload: dict):
        data = json.dumps(payload, ensure_ascii=False)
        keep = []
        for ws in self.active:
            try:
                await ws.send_text(data)
                keep.append(ws)
            except Exception:
                pass
        self.active = keep

ws_manager = WSManager()

def ensure_dirs():
    OVERLAY_DIR.mkdir(parents=True, exist_ok=True)

def load_fields() -> Dict[str, Any]:
    with open(SCHEMA_FILE, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    fields = data.get("fields", {})
    if not isinstance(fields, dict) or not fields:
        raise RuntimeError("Champ 'fields' invalide dans le schema.")
    return fields

FIELDS = load_fields()
ensure_dirs()

def path_of(key: str) -> Path:
    spec = FIELDS[key]
    return OVERLAY_DIR / spec["file"]

def safe_write(p: Path, txt: str):
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write((txt or "").rstrip("\n") + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)

def read_txt(p: Path) -> str:
    if not p.exists(): return ""
    return p.read_text(encoding="utf-8", errors="ignore").strip()

def validate(spec: Dict[str, Any], value: str) -> str:
    t = spec.get("type", "text")
    if t == "number":
        try:
            n = int(str(value).strip())
        except ValueError:
            raise HTTPException(400, "Nombre attendu")
        n = max(n, int(spec.get("min", n)))
        n = min(n, int(spec.get("max", n)))
        return str(n)
    if t == "pattern":
        pat = spec.get("pattern")
        if pat and not re.match(pat, str(value).strip()):
            raise HTTPException(400, "Format invalide")
        return str(value).strip()
    return str(value)

# create missing files
for k, spec in FIELDS.items():
    p = path_of(k)
    if not p.exists(): safe_write(p, "")

def check_pin(request: Request):
    if APP_PIN and request.headers.get("X-Auth-Pin", "") != APP_PIN:
        raise HTTPException(401, "PIN invalide")

@app.get("/", response_class=HTMLResponse)
def index():
    return (BASE_DIR / "static" / "index.html").read_text(encoding="utf-8")

@app.get("/api/fields")
def list_fields():
    out = {}
    for k, spec in FIELDS.items():
        p = path_of(k)
        out[k] = {**spec, "value": read_txt(p)}
    return {"overlay_dir": str(OVERLAY_DIR), "fields": out}

@app.put("/api/fields/{key}")
async def update_field(key: str, request: Request):
    check_pin(request)
    if key not in FIELDS: raise HTTPException(404, "Champ inconnu")
    spec = FIELDS[key]
    data = await request.json()
    value = validate(spec, data.get("value", ""))
    safe_write(path_of(key), value)
    await ws_manager.broadcast({"type":"update","key":key,"value":value})

    if key == "a_club_id":
        sync_team_logo("A", value)
    elif key == "b_club_id":
        sync_team_logo("B", value)

    return {"ok": True, "key": key, "value": value}

@app.post("/api/fields/{key}/inc")
async def inc_field(key: str, request: Request):
    check_pin(request)
    if key not in FIELDS: raise HTTPException(404, "Champ inconnu")
    spec = FIELDS[key]
    if spec.get("type") != "number": raise HTTPException(400, "Incrément non applicable")
    step = 1
    try:
        body = await request.json()
        if isinstance(body, dict) and "step" in body: step = int(body["step"])
    except Exception:
        pass
    cur = read_txt(path_of(key)) or "0"
    try: cur_n = int(cur)
    except: cur_n = 0
    new_val = validate(spec, str(cur_n + step))
    safe_write(path_of(key), new_val)
    await ws_manager.broadcast({"type":"update","key":key,"value":new_val})
    return {"ok": True, "key": key, "value": new_val}

@app.post("/api/actions/reset_set")
async def reset_set(request: Request):
    check_pin(request)
    touched = []
    for k in ["a_setscore", "b_setscore", "timer"]:
        if k in FIELDS:
            safe_write(path_of(k), "0" if FIELDS[k].get("type")=="number" else "")
            touched.append(k)
            await ws_manager.broadcast({"type":"update","key":k,"value":read_txt(path_of(k))})
    return {"ok": True, "touched": touched}

@app.post("/api/actions/reset_match")
async def reset_match(request: Request):
    check_pin(request)
    defaults = {
        "a_sets":"0","b_sets":"0","a_setscore":"0","b_setscore":"0",
        "set_current":"1","timer":"","serving":"A",
        "a_timeouts":"2","b_timeouts":"2",
        "a_fouls":"0","b_fouls":"0",
        "set1_a":"", "set1_b":"", "set2_a":"", "set2_b":"",
        "set3_a":"", "set3_b":"", "set4_a":"", "set4_b":"",
        "set5_a":"", "set5_b":""
    }
    touched = []
    for k,v in defaults.items():
        if k in FIELDS:
            safe_write(path_of(k), v)
            touched.append(k)
            await ws_manager.broadcast({"type":"update","key":k,"value":v})
    return {"ok": True, "touched": touched}

@app.post("/api/actions/next_set")
async def next_set(request: Request):
    check_pin(request)
    # finalize current set into setX_a/setX_b, bump sets for winner, set_current+1, reset running scores
    try:
        set_cur = int(read_txt(path_of("set_current")) or "1")
    except Exception:
        set_cur = 1
    if set_cur < 1: set_cur = 1
    if set_cur > 5: set_cur = 5
    a = int(read_txt(path_of("a_setscore")) or "0")
    b = int(read_txt(path_of("b_setscore")) or "0")

    # store final
    key_a = f"set{set_cur}_a"
    key_b = f"set{set_cur}_b"
    if key_a in FIELDS: safe_write(path_of(key_a), str(a))
    if key_b in FIELDS: safe_write(path_of(key_b), str(b))
    if key_a in FIELDS: await ws_manager.broadcast({"type":"update","key":key_a,"value":str(a)})
    if key_b in FIELDS: await ws_manager.broadcast({"type":"update","key":key_b,"value":str(b)})

    # award set
    if a != b:
        if a > b and "a_sets" in FIELDS:
            cur = int(read_txt(path_of("a_sets")) or "0"); cur += 1
            safe_write(path_of("a_sets"), str(cur))
            await ws_manager.broadcast({"type":"update","key":"a_sets","value":str(cur)})
        elif b > a and "b_sets" in FIELDS:
            cur = int(read_txt(path_of("b_sets")) or "0"); cur += 1
            safe_write(path_of("b_sets"), str(cur))
            await ws_manager.broadcast({"type":"update","key":"b_sets","value":str(cur)})

    # advance set_current if possible
    if set_cur < 5:
        set_cur += 1
        safe_write(path_of("set_current"), str(set_cur))
        await ws_manager.broadcast({"type":"update","key":"set_current","value":str(set_cur)})

    # reset running scores & timer
    for k in ["a_setscore","b_setscore","timer"]:
        if k in FIELDS:
            safe_write(path_of(k), "0" if FIELDS[k].get("type")=="number" else "")
            await ws_manager.broadcast({"type":"update","key":k,"value":read_txt(path_of(k))})
    return {"ok": True, "set_current": set_cur}

@app.post("/api/actions/swap_teams")
async def swap_teams(request: Request):
    check_pin(request)

    # swap A<->B pour les champs principaux + historique par set
    pairs = [
        ("a_name","b_name"),
        ("a_sets","b_sets"),
        ("a_setscore","b_setscore"),
        ("a_timeouts","b_timeouts"),
        ("a_fouls","b_fouls"),
        # ⬇️ on ajoute le swap des IDs club
        ("a_club_id","b_club_id"),
    ]
    for i in range(1, 6):
        pairs.append((f"set{i}_a", f"set{i}_b"))

    # exécuter les swaps
    for left, right in pairs:
        if left in FIELDS and right in FIELDS:
            lv, rv = read_txt(path_of(left)), read_txt(path_of(right))
            safe_write(path_of(left), rv)
            safe_write(path_of(right), lv)
            await ws_manager.broadcast({"type": "update", "key": left, "value": rv})
            await ws_manager.broadcast({"type": "update", "key": right, "value": lv})

    # basculer le service si présent
    if "serving" in FIELDS:
        s = (read_txt(path_of("serving")) or "A").upper()
        s = "B" if s == "A" else "A"
        safe_write(path_of("serving"), s)
        await ws_manager.broadcast({"type": "update", "key": "serving", "value": s})

    # ⬇️ resynchroniser les logos selon les nouveaux IDs club
    try:
        new_a_id = read_txt(path_of("a_club_id")).strip() if "a_club_id" in FIELDS else ""
        new_b_id = read_txt(path_of("b_club_id")).strip() if "b_club_id" in FIELDS else ""
        if new_a_id or new_b_id:
            sync_team_logo("A", new_a_id)
            sync_team_logo("B", new_b_id)
            # (optionnel) notifier un événement spécifique si tu veux
            await ws_manager.broadcast({"type": "logos_updated"})
    except Exception as e:
        print(f"[WARN] swap_teams logos sync: {e}")

    return {"ok": True}


@app.post("/api/actions/set_serving")
async def set_serving(request: Request):
    check_pin(request)
    if "serving" not in FIELDS: raise HTTPException(400, "Champ 'serving' absent")
    data = await request.json()
    val = str(data.get("value","")).upper()
    if val not in ("A","B"): raise HTTPException(400, "Valeur attendue: 'A' ou 'B'")
    safe_write(path_of("serving"), val)
    await ws_manager.broadcast({"type":"update","key":"serving","value":val})
    return {"ok": True, "serving": val}

@app.websocket("/ws")
async def ws(ws: WebSocket):
    await ws_manager.connect(ws)
    try:
        while True: await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)
    except Exception:
        ws_manager.disconnect(ws)

def _slugify(s: str, fallback: str = "x") -> str:
    """ID stable à partir d'un libellé (sans accents, minuscules, tirets)."""
    if not s:
        return fallback
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"[^a-zA-Z0-9]+", "-", s).strip("-").lower()
    return s or fallback

def _normalize_clubs_tree(raw):
    """
    Supporte notamment le format:
    ligues:
      - name: ...
        comites:
          - name: ...
            clubs:
              - id: '123'
                name: 'CLUB'
    + variantes 'leagues'/'committees' et présence éventuelle d'id/label/shortname.
    """
    # Récupérer racine "ligues" ou "leagues"
    root = None
    if isinstance(raw, dict):
        # clés possibles: "ligues" (fr), "leagues" (en)
        root = raw.get("ligues") or raw.get("leagues")
    elif isinstance(raw, list):
        # On accepte aussi directement une liste de ligues
        root = raw
    else:
        root = []

    leagues_out = []

    if isinstance(root, list):
        leagues_iter = root
    elif isinstance(root, dict):
        # Cas rare: dict id->obj
        leagues_iter = [{"id": k, **(v or {})} for k, v in root.items()]
    else:
        leagues_iter = []

    for lg in leagues_iter:
        if not isinstance(lg, dict): 
            continue
        lg_name = (lg.get("name") or lg.get("label") or lg.get("shortname") or lg.get("id") or "").strip()
        lg_id = (lg.get("id") or _slugify(lg_name, "league")).strip()

        # committees key: "comites" (fr), "committees" (en)
        committees_root = lg.get("comites") or lg.get("committees") or []
        if isinstance(committees_root, dict):
            committees_iter = [{"id": k, **(v or {})} for k, v in committees_root.items()]
        else:
            committees_iter = committees_root

        committees_out = []
        for ct in committees_iter:
            if not isinstance(ct, dict):
                continue
            ct_name = (ct.get("name") or ct.get("label") or ct.get("shortname") or ct.get("id") or "").strip()
            ct_id = (ct.get("id") or _slugify(ct_name, "committee")).strip()

            clubs_root = ct.get("clubs") or []
            if isinstance(clubs_root, dict):
                clubs_iter = [{"id": k, **(v or {})} for k, v in clubs_root.items()]
            else:
                clubs_iter = clubs_root

            clubs_out = []
            seen = set()
            for cb in clubs_iter:
                if isinstance(cb, dict):
                    cb_id = str(cb.get("id") or cb.get("code") or cb.get("slug") or cb.get("uid") or _slugify(cb.get("name") or cb.get("label") or "", "club")).strip()
                    cb_name = str(cb.get("name") or cb.get("label") or cb.get("shortname") or cb_id)
                else:
                    # élément non dict -> on le considère comme nom
                    cb_name = str(cb)
                    cb_id = _slugify(cb_name, "club")
                if not cb_id:
                    continue
                if cb_id in seen:
                    # éviter doublons
                    i = 2
                    nid = f"{cb_id}-{i}"
                    while nid in seen:
                        i += 1
                        nid = f"{cb_id}-{i}"
                    cb_id = nid
                seen.add(cb_id)
                clubs_out.append({"id": cb_id, "name": cb_name})

            clubs_out.sort(key=lambda x: x["name"].lower() if isinstance(x["name"], str) else str(x["name"]))
            committees_out.append({"id": ct_id, "name": ct_name, "clubs": clubs_out})

        committees_out.sort(key=lambda x: x["name"].lower() if isinstance(x["name"], str) else str(x["name"]))
        leagues_out.append({"id": lg_id, "name": lg_name, "committees": committees_out})

    leagues_out.sort(key=lambda x: x["name"].lower() if isinstance(x["name"], str) else str(x["name"]))
    return {"leagues": leagues_out}

@app.get("/api/clubs_tree")
def api_clubs_tree():
    try:
        if not CLUBS_FILE.exists():
            return {"leagues": []}
        with open(CLUBS_FILE, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        return _normalize_clubs_tree(raw)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Lecture/parse clubs.yaml impossible: {e}")

def sync_team_logo(side: str, club_id: str):
    """
    side: 'A' ou 'B'
    club_id: identifiant du club (ex. '773769')
    Copie static/clubs/<id>.png -> overlay/logo_teamA.png (ou B).
    Si le logo source n'existe pas, on utilise le logo par défaut 0000000.png.
    """
    try:
        side = side.upper()
        src = CLUB_LOGOS_DIR / f"{club_id}.png"
        dst = OVERLAY_DIR / f"logo_team{side}.png"
        if club_id and src.exists():
            shutil.copyfile(src, dst)
            os.chmod(dst, 0o655)
        else:
            # Utiliser le logo par défaut si le logo club n'existe pas
            default_logo = CLUB_LOGOS_DIR / "0000000.png"
            if default_logo.exists():
                shutil.copyfile(default_logo, dst)
                os.chmod(dst, 0o655)
            else:
                # Si aucun logo par défaut, supprimer l'ancien logo
                if dst.exists():
                    dst.unlink()
    except Exception as e:
        print(f"[WARN] sync_team_logo({side}, {club_id}) : {e}")
