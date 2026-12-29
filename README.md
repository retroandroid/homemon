# HomeMon

## Main host

Install Docker Compose. On the server, run:

```sh
./start
```

Open [HomeMon](http://127.0.0.1:8170/) and choose **Main host**. The server enrolls itself automatically and starts
sending readings. Its device identity is stored in a Docker volume.

To connect devices on your LAN, start with `./start lan 192.168.1.10`
using your server’s private IP. Run `./start ca > homemon-ca.pem` on
the server, then [transfer and trust that CA](docs/deployment.md#private-tls-and-remote-enrollment)
on the laptop. This enables the private HTTPS pairing link.

## Add a device

1. Click **Find devices** on the host and open its pairing link on the laptop.
2. Name the laptop and click **Ready to connect**. Leave the page open.
3. On the host, click **Refresh waiting devices** and approve it.
   Run `./start token` to get the host admin token.
4. On the laptop, install [uv](https://docs.astral.sh/uv/) and paste the
   displayed `./join` command into its HomeMon checkout. Paste the device
   token when prompted. The agent sends readings while it runs.

The finder shows devices waiting on your pairing page. To view the full
dashboard from another computer, use
`ssh -NL 8170:127.0.0.1:8170 user@home-server` and open the same dashboard URL.

`./start stop` stops HomeMon and keeps your data.

[Deployment](docs/deployment.md) · [Sensors and VMs](docs/sensors.md) · [Backups](docs/operations.md)
