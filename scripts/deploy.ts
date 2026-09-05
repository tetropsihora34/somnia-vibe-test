import { ethers, network } from "hardhat";

// Deploys SomniaGreeter to the selected network. Requires PRIVATE_KEY to be set
// (and funded with STT/SOMI) when targeting a live Somnia network.
async function main() {
  const initialGreeting = process.env.GREETING || "gm, Somnia";

  const signers = await ethers.getSigners();
  if (signers.length === 0) {
    throw new Error(
      "No signer configured. Set PRIVATE_KEY in your environment to deploy to a live network."
    );
  }
  const deployer = signers[0];
  const balance = await ethers.provider.getBalance(deployer.address);

  console.log(`Network:  ${network.name}`);
  console.log(`Deployer: ${deployer.address}`);
  console.log(`Balance:  ${ethers.formatEther(balance)}`);

  const Greeter = await ethers.getContractFactory("SomniaGreeter");
  const greeter = await Greeter.deploy(initialGreeting);
  await greeter.waitForDeployment();

  const address = await greeter.getAddress();
  console.log(`\nSomniaGreeter deployed to: ${address}`);
  console.log(`Initial greeting: "${await greeter.greet()}"`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
