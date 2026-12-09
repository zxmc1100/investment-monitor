"""HTTP surface: JSON API, SSE stream and the SPA.
Bound to 127.0.0.1 by monitor.server.run; reached from another device only through `tailscale serve` (settings
remote_host, its https name — an iPad's).
Every refusal is {"detail": {"error": <one short uppercase line, as the terminal shows it>, ...data}}."""
import asyncio
import hashlib
import logging
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urlsplit

from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from monitor import config
from monitor.alerts import watchlist
from monitor.data.buffer import cached_quotes
from monitor.portfolio import books
from monitor.portfolio.ledger import CSVError, parse_portfolio
from monitor.screens import trades as trades_screen
from monitor.screens.identity import identify
from monitor.portfolio.tradebook import Blocked, Conflict, Invalid, Missing, TradeBook
from monitor.server.alerting import AlertLoop, AlertService
from monitor.server.engine import Engine
from monitor.server.idle import IdleWatch, stop_server
from monitor.server.schedule import BuildSchedule
from monitor.server.stream import sse_stream
from monitor.universe import lookup

log = logging.getLogger("monitor.server")

class _GzipExceptStream:
    """gzip every response except the SSE stream — compressing it would buffer live events."""

    def __init__(self, app, minimum_size: int = 1024):
        self.app = app
        self.gz = GZipMiddleware(app, minimum_size=minimum_size)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope.get("path") == "/api/stream":
            await self.app(scope, receive, send)
        else:
            await self.gz(scope, receive, send)


class _KnownHosts:
    """DNS-rebinding guard: a hostile page rebinding its name to 127.0.0.1 must not read private payloads. The Host
    must be localhost, 127.0.0.1 or settings' remote_host — read per request, so a settings change needs no restart."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        config.refresh_settings()                          # one stat: else only a screen's compute re-reads it
        hosts = ["127.0.0.1", "localhost", *filter(None, [config.SETTINGS["remote_host"]])]
        await TrustedHostMiddleware(self.app, allowed_hosts=hosts)(scope, receive, send)


def _own_origins(host: str) -> set[str]:
    """This terminal's origins for a request whose Host header is `host` (already allow-listed): the same port under
    either loopback name, and remote_host's https origin (tailscale serve) under any Host — the proxy may rename it."""
    port = host.rsplit(":", 1)[1] if ":" in host else ""
    own = {f"http://{name}{':' + port if port else ''}" for name in ("localhost", "127.0.0.1")}
    if remote := config.SETTINGS["remote_host"]:
        own.add(f"https://{remote}")
        if host.split(":")[0] == remote:
            own.add(f"https://{host}")                     # tailscale serve on another https port
    return own


def frame_ancestors(*cashflow_urls: str) -> str:
    """Who may show the terminal in a frame: itself and, once settings.toml names it, Cashflow Monitor (its
    full-screen switch, web/app/peer.js) at each address it is named at — a loopback one under either name — no
    other page."""
    out = "frame-ancestors 'self'"
    for url in filter(None, cashflow_urls):
        u = urlsplit(url)
        names = ("localhost", "127.0.0.1") if u.hostname in ("localhost", "127.0.0.1") else (u.hostname,)
        port = f":{u.port}" if u.port else ""
        out += "".join(f" {u.scheme}://{n}{port}" for n in names)
    return out


class _SameOriginWrites:
    """CSRF guard: a state-changing request (POST / PUT / PATCH / DELETE) that carries an Origin header must
    come from this terminal's own page — http://localhost:<port> or http://127.0.0.1:<port>, the port its
    Host names — else 403. A page on another site (or another local port) cannot make the browser BUILD,
    REFRESH, WATCH, ALERT or set prefs. No Origin (curl, scripts) passes; reads pass; the Host allow-list
    already stops DNS rebinding."""
    WRITES = frozenset({"POST", "PUT", "PATCH", "DELETE"})

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in self.WRITES:
            hdr = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
            origin = hdr.get("origin")
            if origin is not None and origin not in _own_origins(hdr.get("host", "")):
                await JSONResponse({"detail": {"error": "CROSS-ORIGIN WRITE REFUSED", "origin": origin}},
                                   status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def quote_check(ticker: str, buffer_dir: Path | None = None) -> dict | None:
    """TRADES' one quote for a ticker new to your file, through the quote buffer (a ticker PORT already quoted
    costs no network): {price, …, ccy?} or None when Yahoo has none."""
    quotes, _, _ = cached_quotes([ticker], buffer_dir=buffer_dir)
    return quotes.get(ticker)


def terminal_book(engine: Engine, csv: Path | None = None) -> TradeBook:
    """The terminal's TradeBook over the engine's input/portfolio.csv (or `csv`, another book's): Yahoo for new
    tickers; an ISIN (a broker export's) by lookup.resolve_isin — settings [isins], then the held line of the same
    name, …"""
    csv, memo = Path(engine.ctx.portfolio_csv if csv is None else csv), {}

    def held() -> dict[str, str]:
        """{ticker: name} of every line in your file — names as the terminal already knows them, no network; read
        once per version of the file (an export asks for every row)."""
        try:
            stamp = csv.stat().st_mtime_ns
            if stamp not in memo:
                tickers = {t["ticker"] for t in parse_portfolio(csv)["transactions"]}
                memo.clear()
                memo[stamp] = {t: r["name"] for t, r in identify(tickers, buffer_dir=engine.ctx.buffer_dir,
                                                                   max_asks=0).items()}
            return memo[stamp]
        except Exception:
            return {}

    def isin(code: str, name: str = "", alias: str = "") -> str | None:
        return lookup.resolve_isin(code, name, held(), alias=alias, overrides=config.SETTINGS["isins"],
                                   buffer_dir=engine.ctx.buffer_dir)
    return TradeBook(csv, quote=lambda t: quote_check(t, engine.ctx.buffer_dir), isin=isin)


class _Revalidated(StaticFiles):
    """The page's scripts and styles: the browser asks every load (a cheap 304 while unchanged). Without a
    Cache-Control Chrome guesses a lifetime and kept running old scripts after an update."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


class _Touch:
    """Every request restarts the idle watch's minutes."""

    def __init__(self, app, watch: IdleWatch):
        self.app, self.watch = app, watch

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            self.watch.touch()
        await self.app(scope, receive, send)


def web_version(web_dir: Path) -> str:
    """The page code's version: changes with any file under web/. An iPad's page compares it (api.js remote)."""
    h = hashlib.sha1()
    for f in sorted(p for p in web_dir.rglob("*") if p.is_file()):
        st = f.stat()
        h.update(f"{f.relative_to(web_dir)}:{st.st_mtime_ns}:{st.st_size};".encode())
    return h.hexdigest()[:12]


def _idle_minutes() -> float | None:
    """The macOS service's idle stop (monitor.server.service sets MONITOR_IDLE_EXIT_MIN); None: never."""
    try:
        return float(os.environ["MONITOR_IDLE_EXIT_MIN"]) or None
    except (KeyError, ValueError):
        return None


def create_app(engine: Engine | None = None, *, web_dir: Path = config.WEB_DIR,
               schedule_file: Path | None = config.SCHEDULE_FILE, trade_book: TradeBook | None = None,
               idle_minutes: float | None = None) -> FastAPI:
    engine = engine or Engine.default()
    alerts = AlertService(engine, engine.ctx.alerts) if engine.ctx.alerts is not None else None
    mine = trade_book or terminal_book(engine)
    idle_minutes = idle_minutes if idle_minutes is not None else _idle_minutes()
    idle = (IdleWatch(idle_minutes, tabs=lambda: engine.broker.subscribers, busy=engine.runner.busy,
                      stop=stop_server)
            if idle_minutes else None)

    @asynccontextmanager
    async def lifespan(_app):
        # the alert loop lives exactly as long as the server: cancelled on shutdown / reload
        try:
            engine.prune_params()           # housekeeping: never blocks the server from starting
        except Exception:
            log.warning("pruning stored parameter screens failed", exc_info=True)
        task = asyncio.create_task(AlertLoop(engine).run()) if alerts is not None else None
        _app.state.alert_task = task
        monthly = any(s.monthly or s.daily for s in engine.screens.values())  # rebuilt at each month's start / day
        sched = asyncio.create_task(BuildSchedule(engine, schedule_file).run()) if monthly else None
        _app.state.build_task = sched
        watch = asyncio.create_task(idle.run()) if idle is not None else None
        try:
            yield
        finally:
            for t in (task, sched, watch):
                if t is not None:
                    t.cancel()
                    with suppress(asyncio.CancelledError):
                        await t
            engine.shutdown()                            # workers + any build child

    app = FastAPI(title="Investment Monitor", docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=lifespan)
    app.state.engine = engine
    app.state.alerts = alerts
    app.state.idle = idle
    if idle is not None:
        app.add_middleware(_Touch, watch=idle)
    app.add_middleware(_KnownHosts)                        # DNS rebinding: only this Mac's names and remote_host
    app.add_middleware(_SameOriginWrites)                  # CSRF: writes only from this terminal's own page
    app.add_middleware(_GzipExceptStream)

    @app.exception_handler(RequestValidationError)
    async def malformed(_request, _exc):                  # a body that is not the JSON a route expects
        return JSONResponse({"detail": {"error": "MALFORMED REQUEST"}}, status_code=422)

    def live_screen(sid: str):
        scr = engine.screens.get(sid.upper())
        if scr is None:
            raise HTTPException(404, {"error": f"UNKNOWN SCREEN {sid.upper()}", "id": sid.upper()})
        if scr.status != "live":
            raise HTTPException(404, {"error": f"{scr.id} — SOON", "id": scr.id})
        return scr

    def resolve(sid: str, param: str | None):
        scr = live_screen(sid)
        if scr.params is None:
            if param is not None:
                raise HTTPException(404, {"error": f"{scr.id} TAKES NO PARAMETER", "id": scr.id, "param": param})
            return scr, None
        if param is None:
            raise HTTPException(404, {"error": f"{scr.id}: {scr.param_name} REQUIRED", "id": scr.id})
        p = param.upper()
        if not engine.accepts(scr.id, p):
            raise HTTPException(404, {"error": f"{p}: {scr.unknown_param}", "id": scr.id, "param": p})
        return scr, p

    @app.get("/api/screens")
    def screens(request: Request):
        remote = request.url.hostname == config.SETTINGS["remote_host"]   # an iPad's CASH: Cashflow Monitor there
        params = {sid: engine.params(sid) for sid, s in engine.screens.items()
                  if s.status == "live" and s.params is not None}
        return {"screens": [s.entry() for s in engine.screens.values()],
                "quote_interval_s": config.QUOTE_INTERVAL_S,
                "params": params, "targets": list(config.PORTFOLIOS),
                "cashflow_url": config.SETTINGS["cashflow_remote_url" if remote else "cashflow_url"] or None,
                "settings_error": config.SETTINGS_ERROR}

    @app.get("/api/screen/{sid}")
    @app.get("/api/screen/{sid}/{param}")
    def screen(sid: str, param: str | None = None):
        scr, p = resolve(sid, param)
        if reason := engine.cold_reason(scr.id):      # e.g. no portfolio yet: say how to start
            return JSONResponse({"screen": scr.id, "param": p, "cold": True, "reason": reason,
                                 "live": engine.live(scr.id, p)}, status_code=202)
        engine.ensure_fresh(scr.id, p)
        payload = engine.payload(scr.id, p)
        if payload is None:
            return JSONResponse({"screen": scr.id, "param": p, "cold": True, "live": engine.live(scr.id, p)},
                                status_code=202)
        return {**payload, "live": engine.live(scr.id, p)}

    @app.post("/api/ensure/{sid}")
    @app.post("/api/ensure/{sid}/{param}")
    def ensure(sid: str, param: str | None = None):
        scr, p = resolve(sid, param)
        jobs = engine.ensure_fresh(scr.id, p)
        return {"jobs": [j.as_dict() for j in jobs], "live": engine.live(scr.id, p), "web": web_version(web_dir)}

    @app.post("/api/refresh/{sid}")
    @app.post("/api/refresh/{sid}/{param}")
    def refresh(sid: str, param: str | None = None, tier: str | None = None):
        scr, p = resolve(sid, param)
        if tier is not None and tier not in scr.tiers:
            raise HTTPException(400, {"error": f"{scr.id} HAS NO TIER '{tier.upper()}' — "
                                               + " · ".join(t.upper() for t in scr.tiers), "tiers": list(scr.tiers)})
        return {"jobs": [j.as_dict() for j in engine.refresh(scr.id, [tier] if tier else None, param=p)]}

    @app.post("/api/build/{sid}")
    def build(sid: str):
        """BUILD <screen>: run the screen's build child now (REFRESH only reloads its artifact)."""
        scr = live_screen(sid)
        if not scr.build_cmd:
            builds = [s.id for s in engine.screens.values() if s.build_cmd]
            raise HTTPException(400, {"error": f"{scr.id} HAS NOTHING TO BUILD"
                                               + (" — " + " · ".join(f"BUILD {b}" for b in builds) if builds else ""),
                                      "builds": builds})
        return {"jobs": [engine.build(scr.id).as_dict()], "eta": scr.build_eta}

    @app.get("/api/prefs")
    def get_prefs():
        return engine.prefs

    @app.post("/api/prefs")
    def set_prefs(body: dict = Body(...)):
        try:
            return engine.set_target(body.get("target", ""))
        except ValueError:
            name = str(body.get("target") or "?").upper()
            raise HTTPException(400, {"error": f"UNKNOWN TARGET {name} — TARGET <{'|'.join(config.PORTFOLIOS)}>",
                                      "targets": list(config.PORTFOLIOS)})

    @app.get("/api/lookup")
    def lookup_route(q: str = ""):
        return lookup.search(q)

    @app.get("/api/geo/tiles/{z}/{x}/{y}")
    def geo_tile(z: int, x: int, y: int):
        """GEO's precise countries as vector tiles (gzipped as kept; none where the open sea is)."""
        from monitor.geo import sources as geo_sources, tiles
        f = geo_sources.GEO_DIR / tiles.FILE
        data = tiles.read(f, z, x, y) if f.is_file() else None
        if data is None:
            return Response(status_code=204)
        return Response(data, media_type="application/x-protobuf",
                        headers={"Content-Encoding": "gzip", "Cache-Control": "max-age=604800"})   # the URL carries ?v=

    @app.get("/api/geo/raster")
    def geo_raster(w: int = Query(..., ge=1, le=400), h: int = Query(..., ge=1, le=200), fit: str | None = None):
        """GEO's countries and zones on a w × h pixel grid (the TUI's map): run-length rows, boxed to `fit`'s country."""
        from monitor.geo import raster
        return JSONResponse(raster.grid(w, h, fit), headers={"Cache-Control": "no-cache"})

    @app.get("/api/geo/{name}")
    def geo_file(name: str):
        """GEO's served files (written by its daily part, too big for its payload): areas, cells, trade."""
        from monitor.geo import model, sources as geo_sources
        if name not in model.SERVED:
            raise HTTPException(status_code=404, detail="no such GEO file")
        f = geo_sources.GEO_DIR / model.SERVED[name][0]
        if not f.is_file():
            return JSONResponse(model.SERVED[name][1])
        return FileResponse(f, media_type="application/json", headers={"Cache-Control": "no-cache"})

    @app.get("/api/watchlist")
    def get_watchlist():
        return watchlist.load(engine.ctx.watchlist)

    @app.post("/api/watchlist")
    def add_watch(body: dict = Body(...)):
        t = str(body.get("ticker") or "").strip().upper()
        hit = lookup.info(t)
        if hit is None:
            raise HTTPException(400, {"error": f"{t or '?'}: NOT A TRADEABLE TICKER"})
        fresh = t not in watchlist.tickers(engine.ctx.watchlist)
        items = watchlist.add(engine.ctx.watchlist, t, hit["name"])
        if fresh:                                       # re-watching changes nothing: no forced MKT recompute
            engine.watchlist_changed()
        return items

    @app.delete("/api/watchlist/{ticker}")
    def del_watch(ticker: str):
        t = ticker.strip().upper()
        if t not in watchlist.tickers(engine.ctx.watchlist):
            raise HTTPException(404, {"error": f"{t}: NOT WATCHED"})
        items = watchlist.remove(engine.ctx.watchlist, t)
        engine.watchlist_changed()
        return items

    def alert_service() -> AlertService:
        if alerts is None:
            raise HTTPException(404, {"error": "ALERTS DISABLED"})
        return alerts

    @app.get("/api/alerts")
    def get_alerts():
        return alert_service().view()

    @app.post("/api/alerts")
    def add_alert(body: dict = Body(...)):
        svc = alert_service()
        try:
            return svc.add(str(body.get("text") or ""))
        except ValueError as e:
            raise HTTPException(400, {"error": str(e)})

    @app.post("/api/alerts/ack")
    def ack_alerts(body: dict = Body(...)):
        svc = alert_service()
        key = "ALL" if body.get("all") is True else str(body.get("id") or "").upper()
        n = svc.ack(key) if key else 0
        if not n and key != "ALL":
            raise HTTPException(404, {"error": f"NO ACTIVE ALERT {key or '?'}"})
        return {"acked": n}

    @app.delete("/api/alerts/{rid}")
    def delete_alert(rid: str):
        try:
            alert_service().remove(rid)
        except KeyError:
            raise HTTPException(404, {"error": f"NO RULE {rid.upper()}"})
        return {"removed": rid.upper()}

    # ── TRADES: your trades, read and written through TradeBook ─────────────────────────────────────
    def written(call):
        """Run a TradeBook write; refusals become one line (409 changed meanwhile, 404 no such row, 400 a wrong
        file, 423 the file is held by another program). A write brings TRADES up to date at once and the
        portfolio screens after it."""
        try:
            out = call()
        except Blocked as e:
            raise HTTPException(423, {"error": str(e)})
        except Conflict:
            raise HTTPException(409, {"error": "YOUR TRADES CHANGED MEANWHILE — RELOADED: CHECK AND SAVE AGAIN"})
        except Missing as e:
            raise HTTPException(404, {"error": str(e)})
        except Invalid as e:
            raise HTTPException(400, {"error": str(e), "errors": e.errors})
        except CSVError as e:                    # never a bare 500 for a file that cannot be read
            raise HTTPException(400, {"error": str(e)})
        try:
            engine.inputs_changed(settle=config.TRADES_SETTLE_S)   # TRADES now; the portfolio screens once settled
        except Exception:                        # the file is written: a recompute hiccup is not the write's failure
            log.warning("recomputing after a trade write failed", exc_info=True)
        return out

    def need_etag(body: dict) -> str:
        tag = body.get("etag")
        if not isinstance(tag, str) or not tag:
            raise HTTPException(400, {"error": "ETAG REQUIRED — RELOAD"})
        return tag

    def need(body: dict, key: str, kind: type):
        value = body.get(key)
        if not isinstance(value, kind):
            raise RequestValidationError([{"loc": ("body", key), "msg": f"{key} must be a {kind.__name__}"}])
        return value

    others: dict[str, TradeBook] = {}             # one TradeBook a file: its lock serializes the writes

    def book_of(name: str | None) -> TradeBook:
        """Your trades, or (?book=<NAME>, BOOK <NAME>) another book's — its first trade creates its folder."""
        name = (name or books.YOU).upper()
        if name == books.YOU:
            return mine
        if not books.valid(name):
            raise HTTPException(404, {"error": f"{name}: {trades_screen.BOOK.unknown_param}"})
        if name not in others:               # setdefault: two first requests at once still share one lock
            others.setdefault(name, terminal_book(engine, books.csv_of(engine.ctx.portfolio_csv, name)))
        return others[name]

    @app.get("/api/trades")
    def get_trades(book: str | None = None):
        return book_of(book).read()

    @app.post("/api/trades")
    def add_trade(body: dict = Body(...), book: str | None = None):
        tag, trade = need_etag(body), need(body, "trade", dict)
        tb = book_of(book)
        return written(lambda: tb.add(tag, trade))

    @app.put("/api/trades/{rid}")
    def edit_trade(rid: str, body: dict = Body(...), book: str | None = None):
        tag, trade = need_etag(body), need(body, "trade", dict)
        tb = book_of(book)
        return written(lambda: tb.update(tag, rid, trade))

    @app.delete("/api/trades/{rid}")
    def delete_trade(rid: str, body: dict = Body(...), book: str | None = None):
        tag, tb = need_etag(body), book_of(book)
        return written(lambda: tb.delete(tag, rid))

    @app.post("/api/trades/preview")
    def preview_trades(body: dict = Body(...), book: str | None = None):
        text, mode = need(body, "text", str), body.get("mode") or "append"
        try:
            return book_of(book).preview(text, mode)
        except Invalid as e:
            raise HTTPException(400, {"error": str(e)})

    @app.post("/api/trades/import")
    def import_trades(body: dict = Body(...), book: str | None = None):
        tag, text, mode = need_etag(body), need(body, "text", str), body.get("mode") or "append"
        tb = book_of(book)
        return written(lambda: tb.import_text(tag, text, mode))

    @app.post("/api/trades/reset")
    def reset_trades(body: dict = Body(...), book: str | None = None):
        tag, tb = need_etag(body), book_of(book)
        return written(lambda: tb.reset(tag))

    @app.post("/api/trades/undo")
    def undo_trades(body: dict = Body(...), book: str | None = None):
        tag, tb = need_etag(body), book_of(book)
        return written(lambda: tb.undo(tag))

    @app.get("/api/jobs")
    def jobs():
        return {"jobs": engine.runner.jobs()}

    @app.get("/api/stream")
    async def stream(request: Request):
        q = engine.broker.subscribe()

        async def events():
            try:
                async for chunk in sse_stream(q):
                    if await request.is_disconnected():
                        break
                    yield chunk
            finally:
                engine.broker.unsubscribe(q)
        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    if (web_dir / "app").is_dir():
        app.mount("/app", _Revalidated(directory=web_dir / "app"), name="app")

    @app.get("/sw.js")                                     # at the root: its scope is the whole terminal
    def service_worker():
        return FileResponse(web_dir / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/")
    def index():
        page = (web_dir / "index.html").read_text(encoding="utf-8").replace(
            '<meta name="im-mode"', f'<meta name="im-web" content="{web_version(web_dir)}">\n<meta name="im-mode"', 1)
        csp = frame_ancestors(config.SETTINGS["cashflow_url"], config.SETTINGS["cashflow_remote_url"])
        return HTMLResponse(page, headers={"Cache-Control": "no-store", "Content-Security-Policy": csp})

    return app
