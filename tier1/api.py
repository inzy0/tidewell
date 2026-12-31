"""Tier 1 local service: onboarding (login -> consent -> device picker), ingestion, sync, egress.

Run:  python -m tier1            (serves http://127.0.0.1:8780, bound to localhost only)
"""
from __future__ import annotations

import base64
import json
import threading
import uuid
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .adapters.base import AdapterError
from .adapters.open_wearables import verify_svix, webhook_user_id
from .adapters.os_aggregator import HealthConnectAdapter
from .adapters.registry import Registry
from .config import Settings, lan_urls
from .consent import ConsentStore
from .crypto import InstallPepper
from .db import Database
from .egress import Egress, PIILeakError
from .intelligence import DEFAULT_PARAMS, PARAM_INFO, Intelligence
from .pairing import Pairing
from .sync_engine import SyncEngine
from .vault import AuthError, Session, Vault

STATIC = Path(__file__).resolve().parent / "static"
WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"
# Only the local dev server may call the API cross-origin; the built site is served same-origin.
DEV_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:4173", "http://127.0.0.1:4173"]


class Register(BaseModel):
    login: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=10, max_length=500)
    display_name: str | None = None
    email: str | None = None
    phone: str | None = None


class Login(BaseModel):
    login: str
    password: str


class PasskeyAuth(BaseModel):
    login: str
    prf_b64: str                       # WebAuthn PRF extension output from the client ceremony
    display_name: str | None = None
    email: str | None = None
    phone: str | None = None


class NewConnection(BaseModel):
    adapter_id: str
    params: dict = {}


class Push(BaseModel):
    stream: str = "inbox"
    items: list[dict]


class FileUpload(BaseModel):
    filename: str
    format: str | None = None
    tz_offset: str | None = None
    device_label: str | None = None
    content_b64: str


class Chat(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


class PhoneClaim(BaseModel):
    token: str | None = Field(None, max_length=200)
    code: str | None = Field(None, max_length=12)
    device: str | None = Field(None, max_length=200)


MAX_UPLOAD = 4 * 1024 ** 3          # an Apple Health export of many years can pass 1 GB
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
# never from another device, even with a session: creating or unlocking a vault happens at the computer
REMOTE_NEVER = ("/api/auth/register", "/api/auth/login", "/api/auth/passkey", "/docs", "/redoc", "/openapi.json")


class PairStart(BaseModel):
    adapter_id: str
    params: dict = {}


class PairSelect(BaseModel):
    address: str


class V2Run(BaseModel):
    pull: bool = False


class V2Params(BaseModel):
    params: dict = {}
    reset: bool = False


class HCPermissions(BaseModel):
    granted_permissions: list[str]
    first_granted_at: str | None = None


def create_app(settings: Settings | None = None, ow_transport=None, tier2_transport=None) -> FastAPI:
    settings = settings or Settings()
    db = Database(settings.db_path)
    pepper = InstallPepper(settings.pepper_path)
    vault = Vault(db, pepper)
    consent = ConsentStore(db)
    registry = Registry(settings, ow_transport=ow_transport)
    engine = SyncEngine(db, vault, consent, registry, backfill_days=settings.backfill_days)
    egress = Egress(db, vault, consent, settings.tier2_url, settings.tier2_hmac_secret, settings.egress_raw,
                    transport=tier2_transport)

    app = FastAPI(title="Tier 1 Device Ingestion & Local Vault", version="1.2.0")
    # allow_private_network answers the browser's local-network check (a public https page calling
    # 127.0.0.1); it is only granted to the origins listed here
    app.add_middleware(CORSMiddleware, allow_origins=DEV_ORIGINS + settings.allowed_origins, allow_methods=["*"],
                       allow_headers=["Authorization", "Content-Type"], allow_private_network=True)
    app.state.db, app.state.vault, app.state.engine, app.state.egress = db, vault, engine, egress
    app.state.consent, app.state.registry, app.state.settings = consent, registry, settings
    try:
        from .adapters.ble_gatt import listen as _ble_listen
        from .adapters.ble_gatt import scan as _ble_scan
        import bleak  # noqa: F401
    except ImportError:
        _ble_scan = _ble_listen = None
    def phone_address():
        return {"public_url": settings.public_url, "lan_enabled": settings.lan,
                "lan_urls": lan_urls(settings.port) if settings.lan else []}

    pairing = Pairing(db, engine, registry, ble_scan=_ble_scan, ble_listen=_ble_listen, vault=vault,
                      address_fn=phone_address)
    public_host = urlparse(settings.public_url).netloc.lower() if settings.public_url else None

    @app.middleware("http")
    async def remote_guard(request: Request, call_next):
        """With home-network access or a public address on, requests not from this computer may claim a
        phone code and use the session it gives, and nothing else: no creating or unlocking a vault."""
        client = (request.client.host if request.client else "") or ""
        host = (request.headers.get("host") or "").lower()
        exposed = settings.lan or public_host is not None
        remote = exposed and (client not in LOOPBACK or (public_host is not None and host == public_host))
        path = request.url.path
        if remote and path.startswith(REMOTE_NEVER):
            return JSONResponse({"detail": "This is only available on the computer that runs the vault."}, 403)
        return await call_next(request)
    intel = Intelligence(db, registry, engine)
    app.state.pairing, app.state.intel = pairing, intel

    def session(authorization: str | None = Header(None)) -> Session:
        token = (authorization or "").removeprefix("Bearer ").strip()
        try:
            return vault.session(token)
        except AuthError:
            raise HTTPException(401, "vault locked: sign in") from None

    def _err(e: Exception, code=400):
        raise HTTPException(code, str(e)) from e

    # ------------------------------------------------------------------ UI
    @app.get("/classic", include_in_schema=False)
    def classic():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/health")
    def health():
        return {"ok": True, "service": "tier1", "version": app.version}

    # ------------------------------------------------------------------ auth
    @app.post("/api/auth/register")
    def register(b: Register):
        try:
            s = vault.register_password(b.login, b.password, b.model_dump(include={"display_name", "email", "phone"}))
        except AuthError as e:
            _err(e, 409)
        return {"token": s.token, "subject_uid": s.subject_uid}

    @app.post("/api/auth/login")
    def login(b: Login):
        try:
            s = vault.login_password(b.login, b.password)
        except AuthError as e:
            _err(e, 401)
        return {"token": s.token, "subject_uid": s.subject_uid}

    @app.post("/api/auth/passkey/register")
    def passkey_register(b: PasskeyAuth):
        try:
            s = vault.register_passkey(b.login, base64.b64decode(b.prf_b64), b.model_dump(include={"display_name", "email", "phone"}))
        except (AuthError, ValueError) as e:
            _err(e, 409)
        return {"token": s.token, "subject_uid": s.subject_uid}

    @app.post("/api/auth/passkey/login")
    def passkey_login(b: PasskeyAuth):
        try:
            s = vault.login_passkey(b.login, base64.b64decode(b.prf_b64))
        except (AuthError, ValueError) as e:
            _err(e, 401)
        return {"token": s.token, "subject_uid": s.subject_uid}

    @app.post("/api/auth/lock")
    def lock(s: Session = Depends(session)):
        vault.lock(s.token)
        return {"locked": True}

    @app.get("/api/me")
    def me(s: Session = Depends(session)):
        pii = vault.read_pii(s)
        masked = {k: (v[:2] + "***" if v else None) for k, v in pii.items()}
        return {"subject_uid": s.subject_uid, "consent_state": consent.state(s.account_id), "pii_masked": masked,
                "note": "PII is shown masked and never leaves this device."}

    # ------------------------------------------------------------------ consent
    @app.get("/api/consent")
    def get_consent(s: Session = Depends(session)):
        return {"state": consent.state(s.account_id), "metrics": consent.matrix(s.account_id)}

    @app.put("/api/consent")
    def put_consent(values: dict[str, dict], s: Session = Depends(session)):
        try:
            consent.set_many(s.account_id, values)
        except ValueError as e:
            _err(e)
        return get_consent(s)

    @app.post("/api/consent/preset/{name}")
    def preset(name: str, s: Session = Depends(session)):
        try:
            consent.preset(s.account_id, name)
        except ValueError as e:
            _err(e)
        return get_consent(s)

    # ------------------------------------------------------------------ device picker
    @app.get("/api/bridges")
    def bridges():
        addr = phone_address() or {}
        return registry.catalog(phone_ok=bool(addr.get("public_url") or addr.get("lan_urls")))

    @app.get("/api/connections")
    def connections(s: Session = Depends(session)):
        rows = db.q("SELECT connection_id, adapter_id, bridge, provider, status, granted_scopes, permission_meta, "
                    "connected_at, updated_at, last_error FROM device_connections WHERE account_id=? ORDER BY connected_at",
                    (s.account_id,))
        out = []
        for r in rows:
            d = dict(r)
            d["granted_scopes"] = json.loads(d["granted_scopes"])
            d["permission_meta"] = json.loads(d["permission_meta"])
            d["streams"] = [dict(c) for c in db.q("SELECT stream, state, health, high_water_utc, backfill_from_utc, "
                                                  "backfill_done_utc, attempts, next_attempt_at, last_error, "
                                                  "last_nonempty_at FROM sync_cursors WHERE connection_id=?",
                                                  (r["connection_id"],))]
            out.append(d)
        return out

    @app.post("/api/connections")
    def connect(b: NewConnection, s: Session = Depends(session)):
        try:
            return engine.create_connection(s, b.adapter_id, b.params)
        except KeyError as e:
            _err(e, 404)
        except AdapterError as e:
            _err(e, 502)

    @app.delete("/api/connections/{cid}")
    def disconnect(cid: str, purge: bool = False, s: Session = Depends(session)):
        try:
            engine.revoke(s, cid, purge_data=purge)
        except KeyError as e:
            _err(e, 404)
        return {"disconnected": cid, "purged": purge}

    @app.post("/api/connections/{cid}/health-connect-permissions")
    def hc_permissions(cid: str, b: HCPermissions, s: Session = Depends(session)):
        st = HealthConnectAdapter().update_permissions(b.model_dump(), engine.clock())
        engine.update_permissions(s, cid, st["granted_scopes"], st["permission_meta"])
        return st

    # ------------------------------------------------------------------ ingestion
    @app.post("/api/ingest/{cid}")
    def ingest(cid: str, b: Push, s: Session = Depends(session)):
        try:
            n = engine.push(s, cid, b.stream, b.items)
        except KeyError as e:
            _err(e, 404)
        except AdapterError as e:
            _err(e, 409)
        return {"queued": n}

    @app.post("/api/ingest/{cid}/file")
    def ingest_file(cid: str, b: FileUpload, s: Session = Depends(session)):
        fmt = (b.format or Path(b.filename).suffix.lstrip(".")).lower()
        if fmt not in ("csv", "json", "fit", "tcx"):
            _err(ValueError(f"unsupported format {fmt!r}"))
        raw = base64.b64decode(b.content_b64)
        item = {"format": fmt, "filename": b.filename, "tz_offset": b.tz_offset, "device_label": b.device_label}
        if fmt == "fit":
            item["content_b64"] = b.content_b64
        else:
            item["text"] = raw.decode("utf-8-sig")
        return ingest(cid, Push(items=[item]), s)

    # ------------------------------------------------------------------ sync + status
    @app.post("/api/sync")
    def sync_all(s: Session = Depends(session)):
        return engine.sync_all(s)

    @app.post("/api/sync/{cid}")
    def sync_one(cid: str, s: Session = Depends(session)):
        try:
            return engine.sync_connection(s, cid).as_dict()
        except KeyError as e:
            _err(e, 404)

    @app.get("/api/status")
    def status(s: Session = Depends(session)):
        rows = db.q("SELECT metric, status, COUNT(*) AS n FROM biometric_events WHERE account_id=? GROUP BY metric, status",
                    (s.account_id,))
        by_metric: dict[str, dict] = {}
        for r in rows:
            by_metric.setdefault(r["metric"], {"active": 0, "superseded": 0})[r["status"]] = r["n"]
        return {"subject_uid": s.subject_uid, "consent_state": consent.state(s.account_id), "events": by_metric,
                "outbox": egress.queue_status()}

    @app.get("/api/events")
    def events(metric: str | None = None, limit: int = 50, include_raw: bool = False, s: Session = Depends(session)):
        sql = "SELECT event_id, status, superseded_by, normalized, raw FROM biometric_events WHERE account_id=?"
        args: list = [s.account_id]
        if metric:
            sql += " AND metric=?"
            args.append(metric)
        sql += " ORDER BY start_epoch_ms DESC LIMIT ?"
        args.append(min(limit, 1000))
        out = []
        for r in db.q(sql, args):
            d = {"event_id": r["event_id"], "status": r["status"], "superseded_by": r["superseded_by"],
                 "normalized": json.loads(r["normalized"])}
            if include_raw:
                d["raw"] = json.loads(r["raw"])
            out.append(d)
        return out

    @app.get("/api/summary")
    def summary(days: int = 30, s: Session = Depends(session)):
        from .assistant import daily_summary
        return daily_summary(db, s.account_id, min(max(days, 1), 365))

    @app.post("/api/chat")
    def chat(b: Chat, s: Session = Depends(session)):
        import os

        from .assistant import answer, is_v2_question, v2_answer
        if is_v2_question(b.question):
            text = v2_answer(b.question, intel.latest_or_run(s, s.account_id))
            if text:
                return {"answer": text, "source": "vault"}
        return answer(db, s.account_id, b.question, os.getenv("TIER1_LLM_URL"), os.getenv("TIER1_LLM_MODEL"))

    # ------------------------------------------------------------------ egress
    @app.get("/api/outbox/preview")
    def outbox_preview(s: Session = Depends(session)):
        return egress.preview(s)

    @app.post("/api/outbox/package")
    def outbox_package(s: Session = Depends(session)):
        try:
            return {"packets": egress.package(s)}
        except PIILeakError as e:
            _err(e, 422)

    @app.post("/api/outbox/flush")
    def outbox_flush(s: Session = Depends(session)):
        return egress.flush()

    # ------------------------------------------------------------------ Open Wearables webhook
    @app.post("/api/webhooks/open-wearables")
    async def ow_webhook(request: Request):
        body = await request.body()
        if not settings.ow_webhook_secret or not verify_svix(settings.ow_webhook_secret, dict(request.headers), body):
            raise HTTPException(401, "bad signature")
        uid = webhook_user_id(body)
        if not uid:
            return {"ignored": True}
        n = 0
        for r in db.q("SELECT connection_id, permission_meta FROM device_connections WHERE adapter_id LIKE 'open_wearables:%'"):
            meta = json.loads(r["permission_meta"])
            if meta.get("ow_user_lookup") == pepper.login_hash("ow:" + uid):
                meta["sync_requested"] = True
                db.x("UPDATE device_connections SET permission_meta=? WHERE connection_id=?", (json.dumps(meta), r["connection_id"]))
                n += 1
        return {"flagged_connections": n}

    # ------------------------------------------------------------------ BLE (needs a Bluetooth adapter)
    @app.get("/api/ble/scan")
    async def ble_scan(timeout: float = 6.0):
        from .adapters.ble_gatt import scan
        try:
            return await scan(timeout)
        except Exception as e:  # no adapter / permission
            raise HTTPException(503, f"Bluetooth unavailable: {e}") from e

    @app.post("/api/ble/listen/{cid}")
    def ble_listen(cid: str, seconds: float = 120, s: Session = Depends(session)):
        import asyncio

        from .adapters.ble_gatt import listen
        conn = db.one("SELECT * FROM device_connections WHERE connection_id=? AND account_id=?", (cid, s.account_id))
        if conn is None or not conn["adapter_id"].startswith("ble:"):
            _err(KeyError("not a BLE connection"), 404)
        sec = vault.open_secrets(s, cid, conn["secrets_ct"])
        profile = conn["adapter_id"].split(":", 1)[1]

        def run():
            stop = asyncio.Event()

            async def main():
                asyncio.get_running_loop().call_later(seconds, stop.set)
                await listen(sec["address"], profile, lambda stream, p: engine.push(s, cid, stream, [p]),
                             hr_window_s=min(60.0, seconds), stop=stop)
            asyncio.run(main())

        threading.Thread(target=run, daemon=True).start()
        return {"listening": cid, "seconds": seconds}

    # ------------------------------------------------------------------ pairing (guided connect flows)
    @app.post("/api/pair")
    def pair_start(b: PairStart, s: Session = Depends(session)):
        try:
            return pairing.start(s, b.adapter_id, b.params)
        except KeyError as e:
            _err(e, 404)
        except PermissionError as e:
            _err(e, 409)
        except RuntimeError as e:
            _err(e, 503)

    @app.get("/api/pair/{sid}")
    def pair_view(sid: str, s: Session = Depends(session)):
        try:
            return pairing.view(s, sid)
        except KeyError as e:
            _err(e, 404)

    @app.post("/api/pair/{sid}/select")
    def pair_select(sid: str, b: PairSelect, s: Session = Depends(session)):
        try:
            return pairing.select(s, sid, b.address)
        except KeyError as e:
            _err(e, 404)

    @app.post("/api/pair/{sid}/check")
    def pair_check(sid: str, s: Session = Depends(session)):
        try:
            return pairing.check(s, sid)
        except KeyError as e:
            _err(e, 404)

    # ------------------------------------------------------------------ phone
    @app.get("/api/phone/address")
    def phone_addr(s: Session = Depends(session)):
        return phone_address()

    @app.post("/api/phone/claim")
    def phone_claim(b: PhoneClaim):
        if not (b.token or b.code):
            _err(ValueError("scan the code, or type the 6 digits shown on the computer"))
        try:
            return pairing.claim(b.token, b.code, b.device)
        except OverflowError as e:
            _err(e, 429)
        except PermissionError as e:
            _err(e, 403)

    @app.put("/api/phone/upload/{cid}")
    async def phone_upload(cid: str, request: Request, filename: str = "upload", days: int | None = 90,
                           tz_offset: str | None = None, s: Session = Depends(session)):
        if days is not None and not (1 <= days <= 36500):
            _err(ValueError("days must be between 1 and 36500, or left out for everything"))
        tmp = settings.data_dir / "uploads"
        tmp.mkdir(parents=True, exist_ok=True)
        path = tmp / f"{uuid.uuid4()}.part"
        size = 0
        try:
            with path.open("wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise ValueError("the file is larger than 4 GB")
                    f.write(chunk)
            if size == 0:
                raise ValueError("the upload was empty")
            return pairing.upload(s, cid, path, Path(filename).name or "upload", days, tz_offset)
        except KeyError as e:
            path.unlink(missing_ok=True)
            _err(e, 404)
        except ValueError as e:
            path.unlink(missing_ok=True)
            _err(e)

    @app.get("/api/phone/upload/{job_id}")
    def phone_upload_view(job_id: str, s: Session = Depends(session)):
        try:
            return pairing.job_view(s, job_id)
        except KeyError as e:
            _err(e, 404)

    @app.post("/api/pair/{sid}/cancel")
    def pair_cancel(sid: str, s: Session = Depends(session)):
        try:
            return pairing.cancel(s, sid)
        except KeyError as e:
            _err(e, 404)

    # ------------------------------------------------------------------ intelligence v2
    @app.get("/api/v2/params")
    def v2_params(s: Session = Depends(session)):
        return {"params": intel.params(s.account_id), "defaults": DEFAULT_PARAMS, "info": PARAM_INFO}

    @app.put("/api/v2/params")
    def v2_set_params(b: V2Params, s: Session = Depends(session)):
        try:
            p = intel.set_params(s.account_id, b.params, reset=b.reset)
        except ValueError as e:
            _err(e, 422)
        return {"params": p, "defaults": DEFAULT_PARAMS, "info": PARAM_INFO}

    @app.post("/api/v2/run")
    def v2_run(b: V2Run, s: Session = Depends(session)):
        return intel.run(s, s.account_id, pull=b.pull, trigger="pull and run" if b.pull else "run")

    @app.get("/api/v2/latest")
    def v2_latest(s: Session = Depends(session)):
        return intel.latest_or_run(s, s.account_id)

    @app.get("/api/v2/history")
    def v2_history(s: Session = Depends(session)):
        return intel.history(s.account_id)

    # The cinematic web app (web/dist) when built; otherwise the classic page.
    if (WEB_DIST / "index.html").exists():
        app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
    else:
        @app.get("/", include_in_schema=False)
        def index():
            return FileResponse(STATIC / "index.html")

    return app
