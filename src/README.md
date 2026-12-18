# Source Code

Contains the main implementation of the Dynamic Host Blocking System.

## Components

- `controller/` – OS-Ken SDN controller responsible for managing OpenFlow rules and blocking or unblocking hosts.
- `detector/` – TCP connection monitoring server and client. Detects excessive connection activity and communicates blocking requests to the controller.
- `topology/` – Mininet network topology used to simulate the network environment.

Each component is separated into its own directory.
