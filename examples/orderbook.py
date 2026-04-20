import asyncio
import json
import os
import websockets

SYMBOL = "btcusdt"
DEPTH_LEVELS = 10
WS_URL = f"wss://stream.binance.com:9443/ws/{SYMBOL}@depth"


class OrderBook:
    def __init__(self):
        self.bids: dict[float, float] = {}  # price -> quantity
        self.asks: dict[float, float] = {}
        self.last_update_id = 0

    def apply_update(self, data: dict):
        self.last_update_id = data["u"]
        for price, qty in data["b"]:
            price, qty = float(price), float(qty)
            if qty == 0:
                self.bids.pop(price, None)
            else:
                self.bids[price] = qty
        for price, qty in data["a"]:
            price, qty = float(price), float(qty)
            if qty == 0:
                self.asks.pop(price, None)
            else:
                self.asks[price] = qty

    def top_bids(self, n=DEPTH_LEVELS):
        return sorted(self.bids.items(), key=lambda x: -x[0])[:n]

    def top_asks(self, n=DEPTH_LEVELS):
        return sorted(self.asks.items(), key=lambda x: x[0])[:n]

    def spread(self):
        if not self.bids or not self.asks:
            return None
        best_bid = max(self.bids)
        best_ask = min(self.asks)
        return best_ask - best_bid


def print_book(book: OrderBook):
    asks = list(reversed(book.top_asks()))  # highest ask at top
    bids = book.top_bids()
    spread = book.spread()

    os.system('cls')
    print(f"{'PRICE':>12}  {'QTY':>12}  SIDE")
    print("-" * 36)
    for price, qty in asks:
        print(f"{price:>12.2f}  {qty:>12.6f}  ASK")
    print(f"\n  spread: {spread:.2f}\n" if spread else "")
    for price, qty in bids:
        print(f"{price:>12.2f}  {qty:>12.6f}  BID")


async def stream(book: OrderBook):
    async with websockets.connect(WS_URL) as ws:
        print(f"Connected to Binance {SYMBOL.upper()} order book stream")
        async for message in ws:
            data = json.loads(message)
            book.apply_update(data)
            print_book(book)


async def main():
    book = OrderBook()
    await stream(book)


if __name__ == "__main__":
    asyncio.run(main())
