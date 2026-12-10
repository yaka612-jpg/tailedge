"""Entry point to start the TailEdge HTTP server."""

from __future__ import annotations

from http.server import ThreadingHTTPServer

from tailedge.app import TailEdgeApp, make_handler
from tailedge.config import load_settings


def main() -> None:
    settings = load_settings()
    app = TailEdgeApp(settings)
    server = ThreadingHTTPServer((settings.host, settings.port), make_handler(app))
    print(f"TailEdge running at http://{settings.host}:{settings.port}")
    print(f"CoinGecko tier: {settings.coingecko_api_tier} | Solana RPC: {settings.solana_rpc_url}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down TailEdge...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
