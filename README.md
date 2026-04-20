# Trading Ladder Simulator

A real-time options market making simulator built for learning market making mechanics.

Live BTC options data from Deribit via WebSocket. Black-Scholes theoretical pricing. Simulated order flow and fill engine. Full P&L breakdown split into edge captured vs inventory risk.

## What it does

- Streams live BTC options chain from Deribit (bid, ask, qty, implied vol)
- Computes Black-Scholes Theo per strike using Deribit mark IV and live BTC spot
- Straddle ladder view: calls left, strike centre, puts right
- Simple and expanded views (toggle): adds Theo, Vega, IV%, Tpos, TO/PTO columns
- Click any bid/ask cell to place an order — supports Limit/GTC, IOC, FOK, Market
- Simulated market flow fills your resting quotes over time
- P&L split into: Edge (fill vs theo), Inventory (theo move since fill), Realized, Total

## Setup

```bash
pip install -r requirements.txt
```

## Run

| OS | Command |
|----|---------|
| Windows | Double-click `launch.bat` |
| Mac / Linux | `chmod +x launch.sh && ./launch.sh` |

Both open the server and browser automatically.

**Manual:**
```bash
uvicorn server:app
```
Then open `http://localhost:8000`. Pick an expiry from the dropdown in the browser.

## Stack

| Layer | Technology |
|-------|-----------|
| Market data | Deribit WebSocket API (options chain, BTC index price) |
| Pricing | Black-Scholes (stdlib math only) |
| Backend | FastAPI + asyncio |
| Transport | WebSocket (server push at 250ms intervals) |
| Frontend | Vanilla HTML/CSS/JS |

## Project structure

```
server.py        FastAPI app, Deribit feed, WebSocket relay
engine.py        Order management, fill simulation, P&L accounting
theo.py          Black-Scholes pricer (price, delta, vega)
index.html       Frontend ladder UI
examples/
  orderbook.py   Standalone Binance order book terminal viewer
  deribit.py     Standalone Deribit options chain terminal viewer
```

## P&L explained

- **Edge**: profit from your quotes being priced favorably vs your model (Theo). Grows as you capture spread.
- **Inventory**: mark-to-market on open positions since fill. Driven by BTC price moves and vol changes — this is the risk you carry while holding inventory.
- **Realized**: locked-in P&L from fully closed positions.
- **Total**: realized + unrealized.
