from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen
from io import StringIO
import csv
import json
import os
import re


HOST = os.environ.get("HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", "4173"))
SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.-]{0,9}$")


def load_finnhub_key():
    key = os.environ.get("FINNHUB_API_KEY", "").strip()
    if key:
        return key
    try:
        with open("finnhub_key.txt", "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


FINNHUB_API_KEY = load_finnhub_key()


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/quote":
            self.handle_quote(parsed)
            return
        if parsed.path == "/api/fundamentals":
            self.handle_fundamentals(parsed)
            return
        super().do_GET()

    def handle_quote(self, parsed):
        symbol = parse_qs(parsed.query).get("symbol", [""])[0].strip().upper()
        if not SYMBOL_RE.match(symbol):
            self.send_json({"error": "Invalid symbol"}, status=400)
            return

        quote = (
            self.fetch_finnhub_quote(symbol)
            or self.fetch_yahoo_quote(symbol)
            or self.fetch_stooq_quote(symbol)
        )
        if quote:
            self.send_json(quote)
            return

        self.send_json({"error": "Live quote unavailable"}, status=502)

    def handle_fundamentals(self, parsed):
        symbol = parse_qs(parsed.query).get("symbol", [""])[0].strip().upper()
        if not SYMBOL_RE.match(symbol):
            self.send_json({"error": "Invalid symbol"}, status=400)
            return
        fundamentals = self.fetch_finnhub_fundamentals(symbol)
        if fundamentals:
            self.send_json(fundamentals)
            return
        self.send_json({"error": "Fundamentals unavailable"}, status=502)

    def fetch_finnhub_quote(self, symbol):
        if not FINNHUB_API_KEY:
            return None
        finnhub_url = f"https://finnhub.io/api/v1/quote?symbol={symbol}&token={FINNHUB_API_KEY}"
        request = Request(finnhub_url, headers={"User-Agent": "Mozilla/5.0 AxionVestPro/1.0"})
        try:
            with urlopen(request, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))
            price = float(payload.get("c") or 0)
            previous_close = float(payload.get("pc") or price)
            if price <= 0:
                return None
            change = float(payload.get("d") or (price - previous_close))
            change_percent = float(payload.get("dp") or ((change / previous_close) * 100 if previous_close else 0))
            return {
                "symbol": symbol,
                "price": price,
                "previousClose": previous_close,
                "change": change,
                "changePercent": change_percent,
                "open": payload.get("o"),
                "high": payload.get("h"),
                "low": payload.get("l"),
                "timestamp": payload.get("t"),
                "source": "Finnhub real-time quote",
            }
        except Exception:
            return None

    def fetch_finnhub_fundamentals(self, symbol):
        if not FINNHUB_API_KEY:
            return None
        try:
            profile_url = f"https://finnhub.io/api/v1/stock/profile2?symbol={symbol}&token={FINNHUB_API_KEY}"
            metric_url = f"https://finnhub.io/api/v1/stock/metric?symbol={symbol}&metric=all&token={FINNHUB_API_KEY}"
            with urlopen(Request(profile_url, headers={"User-Agent": "Mozilla/5.0 AxionVestPro/1.0"}), timeout=10) as response:
                profile = json.loads(response.read().decode("utf-8"))
            with urlopen(Request(metric_url, headers={"User-Agent": "Mozilla/5.0 AxionVestPro/1.0"}), timeout=10) as response:
                metric_payload = json.loads(response.read().decode("utf-8"))
            metric = metric_payload.get("metric", {})
            if not profile and not metric:
                return None
            return {
                "symbol": symbol,
                "name": profile.get("name") or symbol,
                "exchange": profile.get("exchange") or "--",
                "sector": metric.get("gicsSector") or "--",
                "industry": profile.get("finnhubIndustry") or metric.get("gicsSubIndustry") or "--",
                "country": profile.get("country") or "--",
                "currency": profile.get("currency") or "USD",
                "marketCap": profile.get("marketCapitalization"),
                "pe": metric.get("peNormalizedAnnual") or metric.get("peBasicExclExtraTTM"),
                "eps": metric.get("epsBasicExclExtraItemsAnnual") or metric.get("epsBasicExclExtraItemsTTM"),
                "dividendYield": metric.get("dividendYieldIndicatedAnnual"),
                "beta": metric.get("beta"),
                "revenue": metric.get("revenuePerShareAnnual"),
                "grossMargin": metric.get("grossMarginAnnual"),
                "debtToEquity": metric.get("totalDebt/totalEquityAnnual"),
                "employees": profile.get("employeeTotal"),
                "ipo": profile.get("ipo"),
                "weburl": profile.get("weburl"),
                "source": "Finnhub fundamentals",
            }
        except Exception:
            return None

    def fetch_yahoo_quote(self, symbol):
        yahoo_url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=1m&range=1d"
        request = Request(
            yahoo_url,
            headers={
                "User-Agent": "Mozilla/5.0 AxionVestPro/1.0",
                "Accept": "application/json",
            },
        )

        try:
            with urlopen(request, timeout=10) as response:
                payload = json.loads(response.read().decode("utf-8"))
            meta = payload["chart"]["result"][0]["meta"]
            price = meta.get("regularMarketPrice") or meta.get("previousClose")
            previous_close = meta.get("previousClose") or meta.get("chartPreviousClose") or price
            if not isinstance(price, (int, float)) or price <= 0:
                raise ValueError("No price returned")
            change = price - previous_close if previous_close else 0
            change_percent = (change / previous_close) * 100 if previous_close else 0
            return {
                "symbol": symbol,
                "price": price,
                "previousClose": previous_close,
                "change": change,
                "changePercent": change_percent,
                "source": "Yahoo Finance",
            }
        except Exception:
            return None

    def fetch_stooq_quote(self, symbol):
        stooq_symbol = f"{symbol.lower()}.us"
        stooq_url = f"https://stooq.com/q/l/?s={stooq_symbol}&f=sd2t2ohlcv&h&e=csv"
        request = Request(
            stooq_url,
            headers={
                "User-Agent": "Mozilla/5.0 AxionVestPro/1.0",
                "Accept": "text/csv",
            },
        )

        try:
            with urlopen(request, timeout=10) as response:
                csv_text = response.read().decode("utf-8")
            rows = list(csv.DictReader(StringIO(csv_text)))
            if not rows:
                return None
            row = rows[0]
            close = float(row["Close"])
            open_price = float(row["Open"])
            if close <= 0:
                return None
            previous_close = open_price if open_price > 0 else close
            change = close - previous_close
            change_percent = (change / previous_close) * 100 if previous_close else 0
            return {
                "symbol": symbol,
                "price": close,
                "previousClose": previous_close,
                "change": change,
                "changePercent": change_percent,
                "source": "Stooq delayed quote",
            }
        except Exception:
            return None

    def send_json(self, payload, status=200):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"AxionVest Pro running at http://{HOST}:{PORT}/index.html")
    server.serve_forever()
