# 07 — Deploying the Home Assistant integration

End-to-end deployment of local, cloud-free monitoring and control, from a stock
gateway to working entities in Home Assistant. Check
[the README](../README.md#will-it-work-with-my-boiler) first for what is known to
work and what you need.

Two parts:

1. **Put the gateway on your local broker (Mode A).** One-time infrastructure:
   broker, DNS override, self-signed cert. Covered in depth by
   [docs/03](03-local-broker-and-bridge.md); summarised here.
2. **Install the `ariston_local` integration** and add it in Home Assistant.

```
 ┌──────────┐   MQTT/TLS 8883    ┌─────────────┐   MQTT/TLS 8883   ┌─────────────┐
 │ Gateway  │ ─────────────────▶ │  Mosquitto  │ ◀──────────────── │ Home        │
 │ (boiler) │  $EDC/ari/<MAC>/…  │ local broker│   Menu/Par etc.   │ Assistant   │
 └──────────┘                    └─────────────┘                   └─────────────┘
    no cloud                      broker-ari.everyware-cloud.com    this integration
```

The gateway, the broker, and Home Assistant can be three machines or one; only the
broker needs the cert and the DNS name pointed at it.

---

## Part 1 — Gateway onto the local broker (Mode A)

> This takes the device **off the Ariston cloud**: the official app will show it
> offline. Everything still works locally. To go back, revert the DNS override and
> power-cycle (see docs/03).

0. **Get the files** on the machine that will run the broker:

   ```bash
   git clone https://github.com/TheoLeCalvar/ariston-gateway-local-control.git
   cd ariston-gateway-local-control
   ```

1. **Generate the broker cert** (CN/SAN `broker-ari.everyware-cloud.com`, which the
   gateway accepts without validation):

   ```bash
   cd broker && ./make-cert.sh        # writes server.crt / server.key
   ```

2. **Run Mosquitto.** In Docker (recommended for a permanent deployment — it
   auto-restarts and logs to `docker logs`):

   ```bash
   cd broker && docker compose up -d        # uses mosquitto.docker.conf
   docker compose logs -f                    # watch it
   ```

   On a host where you aren't UID 1000, start it with
   `PUID=$(id -u) PGID=$(id -g) docker compose up -d` so mosquitto can read
   `server.key`. Bare-metal alternative: `mosquitto -c mosquitto.conf`.

   > **Home Assistant OS:** there is no Docker Compose there, and the official
   > Mosquitto add-on requires a login, which neither the gateway's cloud
   > credentials nor this integration can satisfy. Run the broker on another
   > machine (a NAS, a Raspberry Pi, a small VM).

   > **Access:** this listener is anonymous, because the gateway logs in with
   > cloud credentials you don't have. Anyone who can reach port 8883 can control
   > the boiler: keep it on the LAN, never forward it, and limit it to the
   > gateway and Home Assistant in your firewall if you can.

   > Already running a broker for zigbee2mqtt? This one is separate and that's
   > fine — or fold it into the existing broker as a second listener. See the note
   > at the end of [docs/03](03-local-broker-and-bridge.md).

3. **Redirect DNS** for `broker-ari.everyware-cloud.com` to the broker's LAN
   address, on the DNS server the gateway uses (the one your DHCP server hands
   out, usually the router). In these examples the broker is `192.168.1.10`:

   | DNS server | override |
   |---|---|
   | dnsmasq | `address=/broker-ari.everyware-cloud.com/192.168.1.10` |
   | Pi-hole | a local DNS record for the name |
   | AdGuard Home | a DNS rewrite for the name |
   | MikroTik | `/ip dns static add name=broker-ari.everyware-cloud.com address=192.168.1.10`, then `/ip dns cache flush` |

   Check it from any machine on the LAN; it must print the broker's address:

   ```bash
   nslookup broker-ari.everyware-cloud.com
   ```

4. **Power-cycle the gateway.** It caches the old cloud IP and holds a long-lived
   TLS session; it won't switch until it reconnects.

**Verify Part 1** before touching Home Assistant. `docker compose logs -f` should
show a new client connecting from the gateway's address. Its client id is the
**gateway MAC**, 12 hex digits like `AABBCCDDEEFF`; note it, the integration
needs it.

Then read a parameter. This needs Python 3 and the Mosquitto clients
(`mosquitto-clients` on Debian/Ubuntu), from the root of the repository:

```bash
# season mode; replace the MAC, and add --host if the broker is on another machine
tools/read_menu.py U_3 --client AABBCCDDEEFF --cafile broker/server.crt --send
```

If nothing arrives: the DNS override isn't in effect, the gateway uses another DNS
server, or it wasn't power-cycled. Don't proceed until a read works.

---

## Part 2 — Install the Home Assistant integration

### Install the component

**With [HACS](https://hacs.xyz)** (recommended: it tells you about updates):

1. HACS → ⋮ → **Custom repositories**: add
   `https://github.com/TheoLeCalvar/ariston-gateway-local-control`, type
   **Integration**.
2. Open **Ariston Local** in HACS and download it.

**By hand:** copy `custom_components/ariston_local/` into the `custom_components/`
folder of your Home Assistant configuration (`/config` on Home Assistant OS, or the
folder you mounted there for a container).

Then **restart Home Assistant**. Its one dependency (`paho-mqtt`) is installed
automatically.

### Add the integration

**Settings → Devices & Services → Add Integration → "Ariston Local"**, then enter:

| field | value |
|---|---|
| **Broker host** | the Mosquitto machine's LAN address (`127.0.0.1` only if HA runs on that machine with host networking) |
| **Broker port** | `8883` |
| **Gateway MAC** | the client id from the topics, e.g. `AABBCCDDEEFF` |
| **CA/cert file** | optional path to `server.crt` on the HA host; leave blank to use TLS without verification (the gateway doesn't verify either) |

The integration's **Options** hold the polling interval (default 60 s) and the
heating zones to show: turn off zones 2 and 3 on a single-zone system.

> If HA runs on a different machine than the broker, "Broker host" is the broker's
> LAN IP, and (if you supply a cert) copy `server.crt` to the HA host.

### What you get

One **Ariston gateway `<MAC>`** device with a thermostat, setpoints, season mode,
holiday mode, schedules, temperatures, pressure, burner state and counters, plus
services for automations. The
[integration's README](../custom_components/ariston_local/README.md#entities)
lists them all. Two optional extras:

- **Energy dashboard:** Settings → Dashboards → Energy, add the two
  *"… energy total"* sensors (heating and DHW) as gas sources. Not the
  "(recent days)" or "(last 13 months)" ones, which go down over time.
- **Weekly schedule card:** see [`lovelace/`](../lovelace/README.md). HACS does
  not install it.

### Verify Part 2

1. The device appears with entities, and the live sensors show plausible values
   (room temp ~your room, flow temp 30–60 °C when heating).
2. **A read:** the Season select / setpoints match what the boiler panel shows.
3. **A safe write:** nudge a zone comfort setpoint by 0.5 °C and confirm the
   boiler panel reflects it; set it back.
4. **Climate:** set the Zone 1 target; the "override active" binary sensor should
   turn on and the panel should show the hold.

---

## Troubleshooting

| symptom | likely cause |
|---|---|
| Integration won't set up ("cannot connect to broker") | broker host/port wrong, or Mosquitto not running / not reachable from HA |
| Set up, but entities are "unavailable" | gateway isn't on the broker, or the MAC is wrong — re-run the Part 1 verification (DNS + power-cycle) |
| Entities stay "unavailable" after the broker or HA restarted | the gateway sometimes doesn't reconnect by itself — power-cycle it or kick it off the Wi-Fi; with a UniFi network, [`extras/unifi-reconnect`](../extras/unifi-reconnect/README.md) automates that |
| No model or firmware on the device page | the gateway only sends them when it connects — power-cycle it while HA is running |
| Reads work, writes rejected | only `U_` user params are writable; the log shows the device `response.code` on anything other than 200 |
| TLS errors in the HA log | supply the `server.crt`, or leave the cert field blank to skip verification |
| Values look wrong by 10× | a parameter's scaling isn't mapped — check `menu_params.json` |

Logs: set the component to debug in `configuration.yaml` —

```yaml
logger:
  logs:
    custom_components.ariston_local: debug
```

## Safety

Writes change real settings on a real boiler. The integration writes only `U_`
(user) parameters, refuses the `DEPLOY-V2` channel, deliberately does **not**
expose connectivity-enable (`6.16.0`, which would cut the gateway off), and
range-checks each entity. Know how to revert a setting from the boiler panel
before the first write.
