# Ariston Local

Local control of an Ariston boiler through its Wi-Fi + Zigbee gateway, from
Home Assistant, with no cloud round-trip.

The gateway has no local API: it only talks to Ariston's cloud, over MQTT/TLS.
It doesn't check the cloud broker's certificate though, so a DNS override can
send it to a broker of your own. This repository has what you need for that:

- a **Home Assistant integration**
  ([`custom_components/ariston_local`](custom_components/ariston_local/README.md)):
  thermostat, setpoints, weekly schedule, holiday mode, energy totals, pressure,
  burner state and counters;
- the **broker** configuration the gateway connects to ([`broker/`](broker/));
- an optional **schedule card** for dashboards ([`lovelace/`](lovelace/README.md));
- the reverse-engineered **protocol notes** ([`docs/`](docs/)) and the
  **command-line tools** used to work it out ([`tools/`](tools/)).

This is an independent project, not affiliated with or supported by Ariston.

## Will it work with my boiler?

It is developed and tested on **one** installation:

| | |
|---|---|
| Gateway model (as it reports itself) | `REM4_OT_ZB` |
| Gateway firmware | `105.15.15b` |
| Cloud broker it connects to | `broker-ari.everyware-cloud.com:8883` |
| Boiler | Chaffoteaux Green Link (its manual covers the Urbia and Serelia), gas, one heating zone |

Other setups may work but are untested. Two things to check first:

- **Which cloud your gateway uses.** Look in your router's or DNS server's log:
  it must connect to `broker-ari.everyware-cloud.com`. Gateways that use another
  host are not supported.
- **Zones.** Zones 2 and 3 have setpoints but no thermostat entity yet.

If you try it on something else, an
[issue](https://github.com/TheoLeCalvar/ariston-gateway-local-control/issues)
with the model and the result is welcome. Remove MAC addresses and serial
numbers from any log you post.

## What you need

- Home Assistant **2025.1 or newer** ([HACS](https://hacs.xyz) recommended).
- A machine that is always on to run a Mosquitto broker, e.g. with Docker. It
  can be the one running Home Assistant.
- A DNS server on your network where you can override one name (most routers,
  Pi-hole, AdGuard Home, dnsmasq…).

**What you give up:** while the override is active, the official Ariston app
shows the boiler offline. Removing the override and restarting the gateway
brings the cloud back.

## Deploy

The short version; [docs/07](docs/07-deployment.md) has the details, the checks
to make at each step and a troubleshooting table.

1. **Start the broker** on the always-on machine:

   ```bash
   git clone https://github.com/TheoLeCalvar/ariston-gateway-local-control.git
   cd ariston-gateway-local-control/broker
   ./make-cert.sh
   PUID=$(id -u) PGID=$(id -g) docker compose up -d
   ```

2. **Override DNS** so that `broker-ari.everyware-cloud.com` resolves to that
   machine's LAN address.
3. **Power-cycle the gateway**, then check that it arrives:
   `docker compose logs -f` shows a new client whose id is the gateway's MAC.
   Note that MAC.
4. **Install the integration**: in HACS, ⋮ → *Custom repositories*, add
   `https://github.com/TheoLeCalvar/ariston-gateway-local-control` with type
   *Integration*, download **Ariston Local**, and restart Home Assistant.
5. **Add it**: Settings → Devices & services → Add integration → *Ariston
   Local*, with the broker's address, port `8883` and the gateway's MAC.

## Safety

- **The broker accepts anyone who can reach it.** The gateway needs an anonymous
  listener, and whoever can connect to port 8883 can control the boiler. Keep it
  on your LAN, never forward that port, and firewall it to the gateway and Home
  Assistant if you can.
- **Writes change a real boiler.** The boiler keeps running its own schedule and
  safety logic if Home Assistant or the broker is down, but know how to revert a
  setting from its panel before your first write.
- **Never publish to the `DEPLOY-V2` topic**: it is the firmware update channel.
  The integration and the tools refuse to.
- Keep `server.key` out of git (it is ignored here).

## Repository layout

```
custom_components/ariston_local/   Home Assistant integration
broker/                            Mosquitto config, Docker Compose file, certificate script
lovelace/                          weekly schedule card
extras/unifi-reconnect/            reconnect the gateway's Wi-Fi through UniFi if it stays offline
docs/
  01-discovery.md                  how the cloud-only MQTT architecture was found
  02-mqtt-protocol.md              topics, connection, Kura payload format
  03-local-broker-and-bridge.md    the three interception modes
  04-ebus-parameters.md            hex metric names as eBUS registers
  05-menu-parameters.md            Menu/Par, the configuration channel
  06-roadmap.md                    override, holiday and energy resources
  07-deployment.md                 full deployment guide
tools/                             protocol CLIs (read/write parameters, capture, decode)
tests/                             Home Assistant tests for the integration
```

## Working on the protocol

The tools need Python 3 and the Mosquitto clients (`mosquitto_sub`,
`mosquitto_pub`); no Python packages. With the gateway on your local broker:

```bash
# everything the gateway publishes, decoded
MQTT_HOST=<broker> tools/live_monitor.sh

# read parameters (a dry run without --send)
tools/read_menu.py U_3 T_8.4.0 --host <broker> --client <GATEWAY_MAC> \
  --cafile broker/server.crt --send
```

To see what the official app sends, `tools/mqtt_mitm.py` sits between the gateway
and the real cloud and logs every message; see
[docs/03](docs/03-local-broker-and-bridge.md). Captures contain your gateway's
identifiers: don't share them unedited.

Tests:

```bash
python3 tools/test_kura.py
python3 -I custom_components/ariston_local/tests/test_protocol.py
pip install -r requirements_test.txt && pytest      # in a virtual environment
```

## License

[MIT](LICENSE).

The integration's one dependency, [paho-mqtt](https://github.com/eclipse-paho/paho.mqtt.python)
(EPL-2.0 or BSD-3-Clause), is installed by Home Assistant and not included here.
`tools/ebus_registers.json` lists register numbers and meanings documented by the
community projects credited in [docs/04](docs/04-ebus-parameters.md#sources); it
is only used by the command-line tools. Ariston is a trademark of its owner.
