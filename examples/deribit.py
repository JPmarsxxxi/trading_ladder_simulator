import asyncio
import json
import os
import httpx
import websockets
from datetime import datetime, timezone

from theo import black_scholes

REST_URL = "https://www.deribit.com/api/v2/public"
WS_URI   = "wss://www.deribit.com/ws/api/v2"
RISK_FREE = 0.0  # crypto has no conventional risk-free rate


def fetch_expiries(currency="BTC") -> dict[str, list[dict]]:
    resp = httpx.get(f"{REST_URL}/get_instruments", params={
        "currency": currency,
        "kind": "option",
        "expired": False
    })
    resp.raise_for_status()
    instruments = resp.json()["result"]

    grouped: dict[str, list[dict]] = {}
    for inst in instruments:
        label = datetime.fromtimestamp(
            inst["expiration_timestamp"] / 1000, tz=timezone.utc
        ).strftime("%d%b%y").upper()
        grouped.setdefault(label, []).append(inst)

    return dict(sorted(grouped.items()))


class OptionsChain:
    def __init__(self):
        self.data: dict[str, dict] = {}
        self.spot: float = 0.0

    def update_ticker(self, instrument: str, tick: dict):
        entry = self.data.setdefault(instrument, {})
        entry.update({
            "bid":     tick.get("best_bid_price", 0),
            "ask":     tick.get("best_ask_price", 0),
            "bid_qty": tick.get("best_bid_amount", 0),
            "ask_qty": tick.get("best_ask_amount", 0),
            "mark_iv": tick.get("mark_iv", 0),
        })

    def rows(self, instruments: list[dict]) -> list[dict]:
        now = datetime.now(tz=timezone.utc).timestamp()
        result = []
        for inst in instruments:
            name    = inst["instrument_name"]
            strike  = inst["strike"]
            expiry  = inst["expiration_timestamp"] / 1000
            T       = max((expiry - now) / (365.25 * 24 * 3600), 0)
            d       = self.data.get(name, {})
            iv      = d.get("mark_iv", 0)
            sigma   = iv / 100

            theo, delta, vega = (0.0, 0.0, 0.0)
            if self.spot > 0 and sigma > 0 and T > 0:
                theo, delta, vega = black_scholes(
                    self.spot, strike, T, RISK_FREE, sigma, inst["option_type"]
                )

            result.append({
                "strike":      strike,
                "option_type": inst["option_type"],
                "bid":         d.get("bid", 0),
                "ask":         d.get("ask", 0),
                "bid_qty":     d.get("bid_qty", 0),
                "ask_qty":     d.get("ask_qty", 0),
                "mark_iv":     iv,
                "theo":        theo,
                "delta":       delta,
                "vega":        vega,
            })
        return result


def print_chain(rows: list[dict], spot: float):
    calls = {r["strike"]: r for r in rows if r["option_type"] == "call"}
    puts  = {r["strike"]: r for r in rows if r["option_type"] == "put"}
    strikes = sorted(set(calls) | set(puts))

    os.system("cls")
    print(f"BTC spot: ${spot:,.2f}\n")

    header = (
        f"{'BidQty':>8} {'Bid':>8} {'Theo':>8} {'Ask':>8} {'AskQty':>8} "
        f"{'IV%':>6} {'Vega':>7}  "
        f"{'STRIKE':^10}  "
        f"{'Vega':>7} {'IV%':>6} {'BidQty':>8} {'Bid':>8} {'Theo':>8} "
        f"{'Ask':>8} {'AskQty':>8}"
    )
    print("--- CALLS " + "-" * (len(header) - 10) + " PUTS ---")
    print(header)
    print("-" * len(header))

    for strike in strikes:
        c = calls.get(strike, {})
        p = puts.get(strike, {})
        print(
            f"{c.get('bid_qty', 0):>8.1f} "
            f"{c.get('bid', 0) * spot:>8.2f} "
            f"{c.get('theo', 0):>8.2f} "
            f"{c.get('ask', 0) * spot:>8.2f} "
            f"{c.get('ask_qty', 0):>8.1f} "
            f"{c.get('mark_iv', 0):>6.1f} "
            f"{c.get('vega', 0):>7.2f}  "
            f"{strike:^10.0f}  "
            f"{p.get('vega', 0):>7.2f} "
            f"{p.get('mark_iv', 0):>6.1f} "
            f"{p.get('bid_qty', 0):>8.1f} "
            f"{p.get('bid', 0) * spot:>8.2f} "
            f"{p.get('theo', 0):>8.2f} "
            f"{p.get('ask', 0) * spot:>8.2f} "
            f"{p.get('ask_qty', 0):>8.1f}"
        )


async def stream(instruments: list[dict]):
    chain = OptionsChain()
    ticker_channels = [
        f"ticker.{inst['instrument_name']}.100ms"
        for inst in instruments
    ]
    channels = ticker_channels + ["deribit_price_index.btc_usd"]

    async with websockets.connect(WS_URI) as ws:
        await ws.send(json.dumps({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "public/subscribe",
            "params": {"channels": channels}
        }))

        print(f"Subscribed to {len(ticker_channels)} instruments + BTC spot index.")

        async for message in ws:
            msg = json.loads(message)
            if msg.get("id") == 1:
                continue

            params = msg.get("params", {})
            channel = params.get("channel", "")
            data    = params.get("data", {})

            if channel == "deribit_price_index.btc_usd":
                chain.spot = data.get("price", chain.spot)

            elif channel.startswith("ticker."):
                instrument = data.get("instrument_name", "")
                if instrument:
                    chain.update_ticker(instrument, data)

            if chain.spot > 0:
                print_chain(chain.rows(instruments), chain.spot)


async def main():
    print("Fetching BTC option expiries...")
    grouped = fetch_expiries()
    expiries = list(grouped.keys())

    for i, e in enumerate(expiries):
        print(f"  {i}: {e}")

    choice = int(input("\nPick expiry index: "))
    selected = expiries[choice]
    instruments = grouped[selected]
    print(f"\nConnecting for {selected} ({len(instruments)} instruments)...")

    await stream(instruments)


if __name__ == "__main__":
    asyncio.run(main())
