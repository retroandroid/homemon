# HomeMon

## Main host

Install Docker Compose, then run this from the HomeMon checkout:

```sh
./start lan
```

Open the **private dashboard link printed in the terminal**. The server starts
reporting its own hardware automatically. Run `./start dashboard` to see the
private link again. Keep the link on the main host.

## Add a Linux device

1. On the main host, open **Find devices** and copy the join command.
2. Run that command from the HomeMon checkout on the device.
3. Back on the host, refresh **Find devices** and approve the matching code.

The join command installs the Python runner if needed. It verifies the server
using the certificate checksum in the command and saves the device credentials
locally. Leave the agent terminal open while it reports. To resume after
reboot, run `./join` in the same checkout.

Use `./start lan SERVER_IP` if the server picked the wrong network interface.
Use `./start` for local-only mode and `./start stop` to stop the server and keep
its data. [Deployment](docs/deployment.md) · [Sensors and VMs](docs/sensors.md) ·
[Backups](docs/operations.md)
