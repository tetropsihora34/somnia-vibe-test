import { ethers, network } from "hardhat";

// Known Somnia deployments, used to sanity-check live connectivity.
// See https://docs.somnia.network/developer/network-info
const MULTICALL3: Record<number, string> = {
  5031: "0x5e44F178E8cF9B2F5409B6f18ce936aB817C5a11", // mainnet
  50312: "0x841b8199E6d3Db3C6f264f6C2bd8848b3cA64223", // testnet
};

const EXPLORERS: Record<number, string> = {
  5031: "https://explorer.somnia.network",
  50312: "https://shannon-explorer.somnia.network",
};

async function main() {
  const provider = ethers.provider;

  console.log(`\nHardhat network selector: ${network.name}`);
  console.log("Querying live chain data...\n");

  const [net, blockNumber, feeData] = await Promise.all([
    provider.getNetwork(),
    provider.getBlockNumber(),
    provider.getFeeData(),
  ]);

  const chainId = Number(net.chainId);
  const block = await provider.getBlock(blockNumber);

  console.log(`Chain ID:        ${chainId}`);
  console.log(`Latest block:    ${blockNumber}`);
  if (block) {
    const ageSeconds = Math.max(0, Math.floor(Date.now() / 1000) - Number(block.timestamp));
    console.log(`Block hash:      ${block.hash}`);
    console.log(`Block timestamp: ${block.timestamp} (${ageSeconds}s ago)`);
    console.log(`Tx in block:     ${block.transactions.length}`);
  }
  if (feeData.gasPrice != null) {
    console.log(`Gas price:       ${ethers.formatUnits(feeData.gasPrice, "gwei")} gwei`);
  }

  const multicall = MULTICALL3[chainId];
  if (multicall) {
    const code = await provider.getCode(multicall);
    const deployed = code !== "0x";
    console.log(`Multicall3:      ${multicall} -> ${deployed ? "deployed" : "MISSING"}`);
    if (!deployed) {
      throw new Error("Expected Multicall3 contract not found at known address");
    }
  }

  const explorer = EXPLORERS[chainId];
  if (explorer) {
    console.log(`Explorer:        ${explorer}`);
  }

  console.log("\nSomnia network connectivity check passed.\n");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
