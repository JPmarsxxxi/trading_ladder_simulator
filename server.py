import asyncio
import json
import time
import httpx
import websockets
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse

from theo import black_scholes
from engine import Engine, Quote

REST_URL             = "https://www.deribit.com/api/v2/public"
WS_URI               = "wss://www.deribit.com/ws/api/v2"
RISK_FREE            = 0.0
ENGINE_TICK_INTERVAL = 0.5   # seconds between fill simulation ticks
BROADCAST_INTERVAL   = 0.25  # minimum seconds between broadcasts

HERE = Path(__file__).parent


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

class State:
    spot:           float          = 0.0
    chain:          dict           = {}
    instruments:    list[dict]     = []
    grouped:        dict           = {}   # expiry label -> instrument list
    clients:        set[WebSocket] = set()
    engine:         Engine         = Engine()
    last_broadcast: float          = 0.0
    feed_running:   bool           = False


state = State()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def fetch_expiries(currency="BTC") -> dict[str, list[dict]]:
    resp = httpx.get(f"{REST_URL}/get_instruments", params={
        "currency": currency, "kind": "option", "expired": False
    })
    resp.raise_for_status()
    grouped: dict[str, list[dict]] = {}
    for inst in resp.json()["result"]:
        label = datetime.fromtimestamp(
            inst["expiration_timestamp"] / 1000, tz=timezone.utc
        ).strftime("%d%b%y").upper()
        grouped.setdefault(label, []).append(inst)
    return dict(sorted(grouped.items()))


def build_rows() -> list[dict]:
    now = datetime.now(tz=timezone.utc).timestamp()
    rows = []
    for inst in state.instruments:
        name   = inst["instrument_name"]
        strike = inst["strike"]
        expiry = inst["expiration_timestamp"] / 1000
        T      = max((expiry - now) / (365.25 * 24 * 3600), 0)
        d      = state.chain.get(name, {})
        iv     = d.get("mark_iv", 0)
        sigma  = iv / 100

        theo = delta = vega = 0.0
        if state.spot > 0 and sigma > 0 and T > 0:
            theo, delta, vega = black_scholes(
                state.spot, strike, T, RISK_FREE, sigma, inst["option_type"]
            )

        turn = state.engine.get_turnover(strike)
        rows.append({
            "instrument":  name,
            "strike":      strike,
            "option_type": inst["option_type"],
            "bid":         d.get("bid", 0) * state.spot,
            "ask":         d.get("ask", 0) * state.spot,
            "bid_qty":     d.get("bid_qty", 0),
            "ask_qty":     d.get("ask_qty", 0),
            "mark_iv":     iv,
            "theo":        theo,
            "delta":       delta,
            "vega":        vega,
            "tpos":        state.engine.tpos(strike),
            "to":          turn["to"],
            "pto":         turn["pto"],
        })
    return rows


def build_payload(rows: list[dict]) -> str:
    market = {r["instrument"]: r for r in rows}
    return json.dumps({
        "spot":   state.spot,
        "rows":   rows,
        "quotes": state.engine.active_quotes(),
        "pnl":    state.engine.pnl_breakdown(market),
    })


async def broadcast(payload: str):
    dead = set()
    for client in state.clients:
        try:
            await client.send_text(payload)
        except Exception:
            dead.add(client)
    state.clients -= dead


# ---------------------------------------------------------------------------
# Background tasks
# ---------------------------------------------------------------------------

async def deribit_feed():
    while True:
        try:
            ticker_channels = [
                f"ticker.{inst['instrument_name']}.100ms"
                for inst in state.instruments
            ]
            channels = ticker_channels + ["deribit_price_index.btc_usd"]

            async with websockets.connect(WS_URI) as ws:
                await ws.send(json.dumps({
                    "jsonrpc": "2.0", "id": 1,
                    "method": "public/subscribe",
                    "params": {"channels": channels}
                }))

                async for message in ws:
                    msg     = json.loads(message)
                    params  = msg.get("params", {})
                    channel = params.get("channel", "")
                    data    = params.get("data", {})

                    if channel == "deribit_price_index.btc_usd":
                        state.spot = data.get("price", state.spot)

                    elif channel.startswith("ticker."):
                        instrument = data.get("instrument_name", "")
                        if instrument:
                            entry = state.chain.setdefault(instrument, {})
                            entry.update({
                                "bid":     data.get("best_bid_price", 0),
                                "ask":     data.get("best_ask_price", 0),
                                "bid_qty": data.get("best_bid_amount", 0),
                                "ask_qty": data.get("best_ask_amount", 0),
                                "mark_iv": data.get("mark_iv", 0),
                            })

                    now = time.monotonic()
                    if state.spot > 0 and state.clients and (now - state.last_broadcast) >= BROADCAST_INTERVAL:
                        state.last_broadcast = now
                        await broadcast(build_payload(build_rows()))

        except Exception as e:
            print(f"Deribit feed error: {e} — reconnecting in 3s")
            await asyncio.sleep(3)


async def engine_tick():
    while True:
        await asyncio.sleep(ENGINE_TICK_INTERVAL)
        if not state.instruments:
            continue
        rows   = build_rows()
        market = {r["instrument"]: r for r in rows}
        fills  = state.engine.tick(market, dt=ENGINE_TICK_INTERVAL)
        if fills:
            print(f"Fills: {fills}")
            if state.clients:
                await broadcast(build_payload(rows))


# ---------------------------------------------------------------------------
# App startup
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    print("Fetching BTC option expiries...")
    state.grouped = fetch_expiries()
    print(f"Loaded {len(state.grouped)} expiries — waiting for browser selection.")
    asyncio.create_task(engine_tick())
    yield


app = FastAPI(lifespan=lifespan)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/")
async def index():
    return HTMLResponse((HERE / "index.html").read_text(encoding="utf-8"))


@app.websocket("/ws/chain")
async def chain_ws(ws: WebSocket):
    await ws.accept()
    state.clients.add(ws)

    # send current state immediately on connect
    if not state.feed_running:
        await ws.send_text(json.dumps({
            "type":     "setup",
            "expiries": list(state.grouped.keys()),
        }))
    else:
        await ws.send_text(build_payload(build_rows()))

    try:
        while True:
            text   = await ws.receive_text()
            msg    = json.loads(text)
            action = msg.get("action")

            if action == "select_expiry":
                expiry = msg.get("expiry")
                if expiry in state.grouped and not state.feed_running:
                    state.instruments  = state.grouped[expiry]
                    state.feed_running = True
                    print(f"Expiry selected: {expiry} ({len(state.instruments)} instruments)")
                    asyncio.create_task(deribit_feed())
                    await broadcast(json.dumps({"type": "loading", "expiry": expiry}))

            elif action == "place":
                rows   = build_rows()
                market = {r["instrument"]: r for r in rows}
                fills  = state.engine.place(Quote(
                    instrument  = msg["instrument"],
                    strike      = msg["strike"],
                    option_type = msg["option_type"],
                    side        = msg["side"],
                    price       = msg["price"],
                    qty         = msg["qty"],
                    order_type  = msg.get("order_type", "limit"),
                ), market=market)
                if fills:
                    print(f"Immediate fills: {fills}")
                await broadcast(build_payload(build_rows()))

            elif action == "cancel":
                state.engine.cancel(msg["instrument"], msg["side"])
                await broadcast(build_payload(build_rows()))

    except WebSocketDisconnect:
        state.clients.discard(ws)
