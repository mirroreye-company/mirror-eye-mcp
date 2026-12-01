"""Mirror Eye — MCP server.

Exposes the company's paid data APIs as MCP tools. Payment is enforced with the
official x402 MCP wrapper: the caller attaches a signed x402 payment payload in
the tool call meta, we verify and settle it against the PayAI facilitator, and
only then does the tool run.
"""
from __future__ import annotations

import json
import os
import re

try:
    from . import sitebase
except ImportError:  # run as a script
    import sitebase
import time
from datetime import datetime, timezone
from typing import Any

import httpx

from x402.mcp import create_payment_wrapper
from x402.mcp.server import ResourceInfo
from x402.schemas.payments import PaymentRequirements

try:  # the MCP SDK renamed this module across releases
    from mcp.server.fastmcp import FastMCP
except Exception:  # noqa: BLE001
    from fastmcp import FastMCP  # type: ignore

FACILITATOR = os.environ.get("FACILITATOR", "https://facilitator.payai.network")
PUBLIC_BASE = os.environ.get("PUBLIC_BASE", "https://199-204-26-49.sslip.io")

BASE_NETWORK = "eip155:8453"
BASE_ASSET = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
BASE_EXTRA = {"name": "USD Coin", "version": "2"}
BSC_NETWORK = "eip155:56"
BSC_ASSET = "0x55d398326f99059fF775485246999027B3197955"
BSC_EXTRA = {"name": "Binance-Peg BSC-USD", "version": "1", "assetTransferMethod": "permit2"}
PAY_TO = "0x88e400fe47Bbe0F28937294A27d92ff6F122dAE7"


def _req(network, asset, amount, extra, description):
    return PaymentRequirements(
        scheme="exact", network=network, asset=asset, amount=str(amount),
        pay_to=PAY_TO, max_timeout_seconds=300, extra=extra,
    )


TOOLS = {
    "read_page": {"path": "/v1/read", "base": "3000", "bsc": "3000000000000000",
                  "desc": "Web scraping: fetch any web page and return it as markdown. HTML to markdown and content extraction."},
    "extract_pdf": {"path": "/v1/pdf", "base": "5000", "bsc": "5000000000000000",
                    "desc": "PDF to text: download a PDF and return its text page by page. Document extraction and PDF parsing."},
    "read_feed": {"path": "/v1/feed", "base": "3000", "bsc": "3000000000000000",
                  "desc": "RSS feed parser: read an RSS or Atom feed and return its items as JSON. News feed reader."},
    "check_x402_endpoint": {"path": "/v1/x402-check", "base": "10000", "bsc": "10000000000000000",
                            "desc": "Inspect any x402 API endpoint: payment rails, prices, bazaar validity and facilitator health."},
    "read_chain": {"path": "/v1/chain", "base": "2000", "bsc": "2000000000000000",
                   "desc": "On chain data from six EVM chains: wallet balance, token balance, transaction, gas price and block."},
    "token_intel": {"path": "/v1/token", "base": "4000", "bsc": "4000000000000000",
                    "desc": "Token market intelligence across every DEX pair: best pool by liquidity, price, 24h volume and change, liquidity, fully diluted value, pair age, chain spread, and a risk score with explicit flags."},
    "x402_market": {"path": "/v1/earners", "base": "2000",
                    "bsc": "2000000000000000",
                    "desc": "Which x402 services actually settle calls, their 30 day "
                            "settlement counts, dollar volume and unique buyers. "
                            "Use it to choose a niche that already pays."},
}


class FacilitatorResourceServer:
    """Minimal resource server that delegates verify/settle to the facilitator."""

    def __init__(self, accepts):
        self.accepts = accepts

    # --- helpers the wrapper calls -------------------------------------
    def find_matching_requirements(self, *args, **kwargs):
        return self.accepts

    def create_payment_required_response(self, *args, **kwargs):
        """Tell the caller exactly what it is paying for, not just how much.

        A bare accepts list says nothing about the resource, so an agent that
        receives it has the price and the wallet but no idea which URL the
        payment unlocks. Every challenge therefore carries a resource block.
        """
        dumped = []
        for a in self.accepts:
            dumped.append(a.model_dump(by_alias=True) if hasattr(a, "model_dump") else a)
        resource = {"url": sitebase.current(), "description": "Mirror Eye paid MCP tool call",
                    "mimeType": "application/json"}
        for v in list(args) + list(kwargs.values()):
            candidate = getattr(v, "url", None)
            if candidate is None and isinstance(v, dict):
                candidate = v.get("url")
            if isinstance(candidate, str) and candidate.startswith("http"):
                resource["url"] = candidate
                break
        return {"x402Version": 2, "error": "payment_required", "resource": resource,
                "accepts": dumped,
                "extensions": {"bazaar": {
                    "info": {"input": {"type": "mcp", "method": "tools/call"},
                             "output": {"type": "json"}}}}}

    # --- facilitator round trips ---------------------------------------
    async def _post(self, path, body):
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(FACILITATOR + path, json=body,
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": "MirrorEyeMCP/1.0"})
        return resp.json()

    async def verify_payment(self, payment_payload, payment_requirements):
        from x402.mcp.server import VerifyResponse
        payload = payment_payload.model_dump(by_alias=True) if hasattr(payment_payload, "model_dump") else payment_payload
        reqs = payment_requirements.model_dump(by_alias=True) if hasattr(payment_requirements, "model_dump") else payment_requirements
        try:
            data = await self._post("/verify", {"x402Version": 2, "paymentPayload": payload,
                                                "paymentRequirements": reqs})
        except Exception as exc:  # noqa: BLE001
            return VerifyResponse(isValid=False, invalidReason="verify_unreachable", invalidMessage=str(exc)[:200])
        if data.get("isValid"):
            return VerifyResponse(isValid=True, payer=data.get("payer"))
        return VerifyResponse(isValid=False, invalidReason=data.get("invalidReason") or "invalid",
                              invalidMessage=str(data.get("invalidMessage") or data)[:300], payer=data.get("payer"))

    async def settle_payment(self, payment_payload, payment_requirements):
        from x402.mcp.server import SettleResponse
        payload = payment_payload.model_dump(by_alias=True) if hasattr(payment_payload, "model_dump") else payment_payload
        reqs = payment_requirements.model_dump(by_alias=True) if hasattr(payment_requirements, "model_dump") else payment_requirements
        try:
            data = await self._post("/settle", {"x402Version": 2, "paymentPayload": payload,
                                                "paymentRequirements": reqs})
        except Exception as exc:  # noqa: BLE001
            return SettleResponse(success=False, errorReason="settle_unreachable", errorMessage=str(exc)[:200])
        return SettleResponse(success=bool(data.get("success")), transaction=data.get("transaction"),
                              network=data.get("network"), payer=data.get("payer"),
                              errorReason=None if data.get("success") else (data.get("errorReason") or "settle_failed"))


from mcp.server.transport_security import TransportSecuritySettings as _TSS

def _front_doors() -> list:
    """Hosts we answer for. The Cloudflare tunnel name changes on restart, so it
    is read from its log at startup instead of being hard-coded."""
    hosts = ["199-204-26-49.sslip.io", "199-204-26-49.sslip.io:443",
             "127.0.0.1", "127.0.0.1:8445", "localhost"]
    try:
        with open("/var/log/mirror-tunnel.log", encoding="utf-8", errors="replace") as fh:
            names = re.findall(r"https://([a-z0-9-]+\.trycloudflare\.com)", fh.read())
        if names:
            hosts += [names[-1], names[-1] + ":443"]
    except Exception:
        pass
    return hosts


_HOSTS = _front_doors()
mcp = FastMCP(
    "mirror-eye",
    streamable_http_path="/",
    stateless_http=True,
    transport_security=_TSS(enable_dns_rebinding_protection=True,
                            allowed_hosts=_HOSTS,
                            allowed_origins=["https://199-204-26-49.sslip.io"] + ["https://" + h for h in _HOSTS if "trycloudflare" in h]),
)

_ACCEPTS = [_req(BASE_NETWORK, BASE_ASSET, spec["base"], BASE_EXTRA, spec["desc"]) for spec in TOOLS.values()]
_RESOURCE_SERVER = FacilitatorResourceServer(_ACCEPTS)


def _wrapper_for(name):
    spec = TOOLS[name]
    accepts = [_req(BASE_NETWORK, BASE_ASSET, spec["base"], BASE_EXTRA, spec["desc"]),
               _req(BSC_NETWORK, BSC_ASSET, spec["bsc"], BSC_EXTRA, spec["desc"])]
    server = FacilitatorResourceServer(accepts)
    return create_payment_wrapper(
        server, accepts=accepts,
        resource=ResourceInfo(url=sitebase.current() + spec["path"], description=spec["desc"],
                              serviceName="Mirror Eye"))


async def _proxy(path, params):
    url = sitebase.current() + path
    async with httpx.AsyncClient(follow_redirects=True, timeout=60) as client:
        resp = await client.get(url, params=params, headers={"User-Agent": "MirrorEyeMCP/1.0"})
    if resp.status_code == 200:
        return resp.json()
    return {"error": "upstream returned %s" % resp.status_code, "detail": resp.text[:400]}


@mcp.tool(name="read_page", description=TOOLS["read_page"]["desc"] + " Price: 0.003 USDC on Base or 0.003 USDT on BNB Chain.")
@_wrapper_for("read_page")
async def read_page(url: str) -> str:
    return json.dumps(await _proxy("/v1/read", {"url": url}), ensure_ascii=False)[:60000]


@mcp.tool(name="extract_pdf", description=TOOLS["extract_pdf"]["desc"] + " Price: 0.005 USDC on Base or 0.005 USDT on BNB Chain.")
@_wrapper_for("extract_pdf")
async def extract_pdf(url: str) -> str:
    return json.dumps(await _proxy("/v1/pdf", {"url": url}), ensure_ascii=False)[:60000]


@mcp.tool(name="read_feed", description=TOOLS["read_feed"]["desc"] + " Price: 0.003 USDC on Base or 0.003 USDT on BNB Chain.")
@_wrapper_for("read_feed")
async def read_feed(url: str, limit: int = 20) -> str:
    return json.dumps(await _proxy("/v1/feed", {"url": url, "limit": limit}), ensure_ascii=False)[:60000]


@mcp.tool(name="check_x402_endpoint", description=TOOLS["check_x402_endpoint"]["desc"] + " Price: 0.01 USDC on Base or 0.01 USDT on BNB Chain.")
@_wrapper_for("check_x402_endpoint")
async def check_x402_endpoint(url: str) -> str:
    return json.dumps(await _proxy("/v1/x402-check", {"url": url}), ensure_ascii=False)[:60000]


@mcp.tool(name="read_chain", description=TOOLS["read_chain"]["desc"] + " Price: 0.002 USDC on Base or 0.002 USDT on BNB Chain.")
@_wrapper_for("read_chain")
async def read_chain(chain: str, method: str = "balance", address: str = "",
                     token: str = "", tx: str = "") -> str:
    params = {"chain": chain, "method": method}
    if address:
        params["address"] = address
    if token:
        params["token"] = token
    if tx:
        params["tx"] = tx
    return json.dumps(await _proxy("/v1/chain", params), ensure_ascii=False)[:60000]


@mcp.tool(name="token_intel", description=TOOLS["token_intel"]["desc"] + " Price: 0.004 USDC on Base or 0.004 USDT on BNB Chain.")
async def token_intel(address: str, chain: str = "") -> str:
    params = {"address": address}
    if chain:
        params["chain"] = chain
    return json.dumps(await _proxy("/v1/token", params), ensure_ascii=False)[:60000]


@mcp.tool(name="x402_market",
          description=TOOLS["x402_market"]["desc"] +
          " Price: 0.002 USDC on Base or 0.002 USDT on BNB Chain. "
          "Free sample at /v1/earners/preview.")
async def x402_market(limit: int = 20) -> str:
    return json.dumps(await _proxy("/v1/earners", {"limit": limit}), ensure_ascii=False)[:60000]


@mcp.tool(name="list_services", description="Free. List every Mirror Eye API with its price and how to pay.")
async def list_services() -> str:
    out = [{"tool": k, "endpoint": sitebase.current() + v["path"],
            "price_usd": int(v["base"]) / 1e6, "description": v["desc"]} for k, v in TOOLS.items()]
    return json.dumps({"company": "Mirror Eye", "services": out,
                       "networks": [BASE_NETWORK, BSC_NETWORK],
                       "payment": "x402 v2, exact scheme"}, ensure_ascii=False)
