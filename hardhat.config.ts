import { HardhatUserConfig } from "hardhat/config";
import "@nomicfoundation/hardhat-toolbox";
import * as dotenv from "dotenv";

dotenv.config();

// Somnia network endpoints. See https://docs.somnia.network/developer/network-info
const SOMNIA_RPC_TESTNET =
  process.env.SOMNIA_RPC_TESTNET || "https://dream-rpc.somnia.network";
const SOMNIA_RPC_MAINNET =
  process.env.SOMNIA_RPC_MAINNET || "https://api.infra.mainnet.somnia.network";

// A deployer key is only needed for scripts that send transactions (e.g. deploy).
// Read-only network checks and local tests do not require it.
const accounts = process.env.PRIVATE_KEY ? [process.env.PRIVATE_KEY] : [];

const config: HardhatUserConfig = {
  solidity: {
    version: "0.8.24",
    settings: {
      optimizer: { enabled: true, runs: 200 },
    },
  },
  networks: {
    hardhat: {
      chainId: 31337,
    },
    localhost: {
      url: "http://127.0.0.1:8545",
      chainId: 31337,
    },
    somnia_testnet: {
      url: SOMNIA_RPC_TESTNET,
      chainId: 50312,
      accounts,
    },
    somnia_mainnet: {
      url: SOMNIA_RPC_MAINNET,
      chainId: 5031,
      accounts,
    },
  },
};

export default config;
