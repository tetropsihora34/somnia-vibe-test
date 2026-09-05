# somnia-vibe-test

Testing [Somnia network](https://docs.somnia.network) capabilities with a
Hardhat + TypeScript development setup.

This project provides a minimal but complete EVM development environment for the
Somnia network: a sample smart contract, local tests, a live network
connectivity check, and a deploy script for both the Shannon Testnet and
Mainnet.

## Networks

| Network | Chain ID | RPC (default) | Currency | Explorer |
| --- | --- | --- | --- | --- |
| Shannon Testnet | `50312` | `https://dream-rpc.somnia.network` | STT | https://shannon-explorer.somnia.network |
| Mainnet | `5031` | `https://api.infra.mainnet.somnia.network` | SOMI | https://explorer.somnia.network |

RPC URLs can be overridden with `SOMNIA_RPC_TESTNET` / `SOMNIA_RPC_MAINNET`.

## Requirements

- Node.js 22+
- npm

## Setup

```bash
npm ci
cp .env.example .env   # optional; only needed to override RPCs or to deploy
```

## Usage

Compile contracts:

```bash
npm run compile
```

Run the local test suite (in-process EVM, no network required):

```bash
npm test
```

Check live connectivity to Somnia (reads chain ID, latest block, gas price, and
verifies the known Multicall3 deployment):

```bash
npm run check:testnet   # Shannon Testnet
npm run check:mainnet   # Mainnet
```

Deploy `SomniaGreeter` (requires a funded `PRIVATE_KEY` in `.env`; get testnet
STT from the [faucet](https://testnet.somnia.network/)):

```bash
npm run deploy:testnet
```

## Project layout

- `contracts/SomniaGreeter.sol` — sample contract (state, events, guards).
- `test/SomniaGreeter.test.ts` — local unit tests.
- `scripts/check-network.ts` — live network capability check.
- `scripts/deploy.ts` — deployment script.
- `hardhat.config.ts` — Somnia testnet/mainnet network configuration.
