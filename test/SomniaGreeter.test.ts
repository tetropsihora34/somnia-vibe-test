import { expect } from "chai";
import { ethers } from "hardhat";

describe("SomniaGreeter", () => {
  async function deploy(initial = "gm, Somnia") {
    const Greeter = await ethers.getContractFactory("SomniaGreeter");
    const greeter = await Greeter.deploy(initial);
    await greeter.waitForDeployment();
    return greeter;
  }

  it("stores the initial greeting", async () => {
    const greeter = await deploy("gm, Somnia");
    expect(await greeter.greet()).to.equal("gm, Somnia");
    expect(await greeter.greetCount()).to.equal(0n);
  });

  it("updates the greeting, increments the count, and emits an event", async () => {
    const [author] = await ethers.getSigners();
    const greeter = await deploy();

    await expect(greeter.setGreeting("wagmi"))
      .to.emit(greeter, "GreetingChanged")
      .withArgs(author.address, "wagmi", 1n);

    expect(await greeter.greet()).to.equal("wagmi");
    expect(await greeter.greetCount()).to.equal(1n);
  });

  it("rejects an empty greeting", async () => {
    const greeter = await deploy();
    await expect(greeter.setGreeting("")).to.be.revertedWith(
      "SomniaGreeter: empty greeting"
    );
  });
});
