// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

/// @title SomniaGreeter
/// @notice A minimal contract used to exercise Somnia network capabilities:
///         reading state, sending transactions, and emitting events.
contract SomniaGreeter {
    string private greeting;
    uint256 public greetCount;

    event GreetingChanged(address indexed author, string newGreeting, uint256 count);

    constructor(string memory initialGreeting) {
        greeting = initialGreeting;
    }

    /// @notice Returns the current greeting.
    function greet() external view returns (string memory) {
        return greeting;
    }

    /// @notice Updates the greeting and emits an event.
    function setGreeting(string calldata newGreeting) external {
        require(bytes(newGreeting).length > 0, "SomniaGreeter: empty greeting");
        greeting = newGreeting;
        greetCount += 1;
        emit GreetingChanged(msg.sender, newGreeting, greetCount);
    }
}
