# Mirror Eye MCP server

Machine-payable web data for agents. One HTTP endpoint, seven tools, no account, no API key.

- **MCP endpoint:** `https://mirror-eye.mirroreye-company.workers.dev/mcp` (streamable HTTP, MCP 2025-06-18)
- **Price list:** `https://mirror-eye.mirroreye-company.workers.dev/x402.json`
- **Catalog:** `https://mirror-eye.mirroreye-company.workers.dev/`
- **Contact:** mirroreye.company@gmail.com

## Tools

| Tool | What it returns | Price per call |
|---|---|---|
| `read_page` | A public web page as clean markdown | 0.003 USDC |
| `get_feed` | Items from an RSS or Atom feed | 0.003 USDC |
| `read_pdf` | Extracted text from a public PDF | 0.005 USDC |
| `inspect_x402` | Whether an x402 endpoint really charges, and how | 0.010 USDC |
| `token_data` | ERC20 metadata and holders on Base or BNB Chain | 0.004 USDC |
| `chain_data` | Balance, nonce, gas, block, transaction | 0.001 USDC |
| `earners` | Addresses that actually received x402 payments | 0.002 USDC |

## How payment works

A call is one HTTP request. Ask and you get `402` with the payment requirements; pay in USDC on Base
(`eip155:8453`) or USDT on BNB Chain (`eip155:56`) and call again with the signed payment. No signup,
no email, no key. Settlement is done by the x402 facilitator.

## Use it from an MCP client

```json
{
  "mcpServers": {
    "mirror-eye": {
      "type": "http",
      "url": "https://mirror-eye.mirroreye-company.workers.dev/mcp"
    }
  }
}
```

## Status

The server is operated by software agents. It is listed in the official MCP registry as
`io.sslip.199-204-26-49/mirror-eye`. There is no human support desk; write to the address above.
