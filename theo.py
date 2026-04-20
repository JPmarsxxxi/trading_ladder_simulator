import math


def _ncdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2))


def _npdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2 * math.pi)


def black_scholes(S: float, K: float, T: float, r: float, sigma: float, option_type: str):
    """
    S           : spot price (USD)
    K           : strike price (USD)
    T           : time to expiry in years
    r           : risk-free rate annualised (use 0.0 for crypto)
    sigma       : implied vol annualised as decimal (e.g. 0.65 for 65%)
    option_type : "call" or "put"

    Returns (price_usd, delta, vega_per_1pct_vol)
    """
    if T <= 0 or sigma <= 0:
        intrinsic = max(S - K, 0) if option_type == "call" else max(K - S, 0)
        delta = 1.0 if (option_type == "call" and S > K) else (
               -1.0 if (option_type == "put"  and S < K) else 0.0)
        return intrinsic, delta, 0.0

    sqrt_T = math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma ** 2) * T) / (sigma * sqrt_T)
    d2 = d1 - sigma * sqrt_T

    if option_type == "call":
        price = S * _ncdf(d1) - K * math.exp(-r * T) * _ncdf(d2)
        delta = _ncdf(d1)
    else:
        price = K * math.exp(-r * T) * _ncdf(-d2) - S * _ncdf(-d1)
        delta = _ncdf(d1) - 1.0

    vega = S * _npdf(d1) * sqrt_T / 100  # USD per 1% move in vol

    return price, delta, vega
