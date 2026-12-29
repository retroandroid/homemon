# HomeMon

See temperatures, resource use, and virtual machines across your Linux devices.

## Start

Install Docker with the Compose plugin. In your HomeMon checkout run:

```sh
./start
```

Open [HomeMon](http://127.0.0.1:8170/). Docker runs the database, API, and dashboard. The first run creates local credentials automatically.

## Add a device

1. Click **Setup → Linux device** in the dashboard. To get the admin token, run `./start token` on the server.
2. Enter the device name and the server address. For a laptop on your LAN, use your [private HTTPS address and CA certificate](docs/deployment.md#private-tls-and-remote-enrollment).
3. Install [uv](https://docs.astral.sh/uv/) on the Linux device. From its HomeMon checkout, paste the **join** command and enter the device token when prompted. Keep the agent running while you test.

The dashboard opens on the server by default. To view it on another computer, run `ssh -NL 8170:127.0.0.1:8170 user@home-server` there and open the same dashboard URL.

Run `./start stop` on the server to stop HomeMon and keep your data.

[Deployment](docs/deployment.md) · [Sensors and VMs](docs/sensors.md) · [Backups and troubleshooting](docs/operations.md) · [Developer checks](docs/status.md)
