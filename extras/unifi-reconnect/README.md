# Reconnect the gateway through UniFi

After the MQTT broker restarts (for example when the Home Assistant host reboots for an update), the gateway sometimes stays disconnected. Kicking it off the Wi-Fi makes it reconnect to the broker. This package does that automatically through the UniFi Network controller.

It works in two parts:

- **`unifi_reconnect.py`** checks that the broker accepts connections, then sends `kick-sta` for the gateway's MAC through the controller's API. It only uses the Python standard library.
- **`ariston_reconnect.yaml`** is an HA package that runs the script.

## When the automation acts

- **After HA starts:** it waits 3 minutes for the gateway to come back on its own.
- **When the climate entity goes unavailable while HA is running:** it acts once the entity has stayed unavailable for 3 minutes.

## What it does then

It tries up to 5 times, stopping as soon as the gateway is back:

1. Kick the gateway off the Wi-Fi.
2. Wait 45 s, then reload the integration so it doesn't wait out HA's setup retry backoff.
3. Wait up to 2 minutes for the climate entity to come back.

If the broker is still down or the controller refuses the request, it logs a warning and tries again 2 minutes later.

## Install

1. Choose how the script signs in to the controller:
   - **UniFi OS or UniFi OS Server (Network 9+):** create an API key in Network → Settings → Control Plane → Integrations.
   - **Classic self-hosted controller:** create a local account with no 2FA and a role that can manage clients.
2. Copy the script to `/config/ariston_reconnect/unifi_reconnect.py` on the HA host.
3. Copy `unifi_reconnect.env.example` to `/config/ariston_reconnect/unifi_reconnect.env` and fill it in.
4. Test the script from the HA terminal:

   ```bash
   python3 /config/ariston_reconnect/unifi_reconnect.py
   ```

   It exits with one of these codes:

   | Code | Meaning |
   | --- | --- |
   | 0 | The gateway was kicked |
   | 1 | Controller error |
   | 2 | Broker down |
   | 3 | Bad config |

5. Copy `ariston_reconnect.yaml` to `/config/packages/`. In it, replace `climate.ariston_gateway_aabbccddeeff_zone_1` with your climate entity.
6. Enable packages in `configuration.yaml` if you haven't already:

   ```yaml
   homeassistant:
     packages: !include_dir_named packages
   ```

7. Restart HA.

With an API key, the script calls the API under `/proxy/network` and sends the key in an `X-API-KEY` header. With a local account, it logs in with `/api/login` and keeps the session cookie.
