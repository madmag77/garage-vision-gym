# The wall TV

A Fire TV smart TV on the garage wall shows core's dashboard full screen in [Fully Kiosk Browser](https://www.fully-kiosk.com).
It keeps its own remote, apps and AirPlay. The `tv` service on the box makes it follow the gym:

- **Sleeps** once three things hold for the idle time (`GYM_TV_IDLE_S`, 10 minutes by default): no workout has been
  open (core's `/healthz` state), the remote has not been pressed, and the dashboard is in front. Fully Kiosk is
  closed first, because its wake lock turns a sleeping TV back on a few minutes later. YouTube, AirPlay or any
  other app in front is left to Fire TV's own sleep settings. If core doesn't answer, the TV is never put to sleep.
- **Wakes for a workout.** When a workout starts (by voice or from the watch), it sends a Wake-on-LAN packet every
  10 s while the TV is off the network, wakes the TV over adb once it is back, and opens the dashboard. About
  7 minutes after going to sleep, Fire TV drops into deep standby and leaves the network; the packet brings it
  back in about 20 s. It gives up after two minutes. A TV switched off during a workout stays off: only a
  workout's start wakes it, and a workout already open when the service starts (after a redeploy) doesn't count.
- **Follows the remote.** Any button wakes the TV as usual. It comes up on Fire TV's home screen, since the
  dashboard was closed when it went to sleep, so for 30 s after any wake the service swaps the home screen for
  the dashboard. A press restarts the idle time. When the remote switches the TV off, Fire TV puts its home screen
  in front as it sleeps, but Fully Kiosk keeps running behind it. The service closes Fully Kiosk then, so it
  can't turn the TV back on.

The service is `python3 -m gymtv.power`: the standard library plus Debian's `adb`. It polls every 5 s, or more
slowly while the TV is off the network, because each adb call waits up to 8 s. Its adb server listens on the box's
loopback port 5038 with no authentication, so anyone with a shell on the box can also reach the TV.

## Setting up a Fire TV

1. **ADB debugging:** Settings → My Fire TV (or Device & Software) → About. Press the centre button 7 times on the
   TV's name, go back, then Developer Options → **ADB debugging** on.
2. **A fixed address:** reserve the TV's address in the router (DHCP reservation). Its MAC address is under
   About → Network.
3. **Fully Kiosk:** it's not in Amazon's store. Download the APK from the
   [download page](https://www.fully-kiosk.com/docs/en/getting-started/downloads) and install it from a computer
   with `adb connect TV_IP:5555 && adb install Fully-Kiosk-Browser-*.apk`. The first connection asks on the TV:
   tick "Always allow from this computer". In its quick start, set the start URL to `http://BOX_IP:8090/`, without
   the token. In Settings → Device Management, turn **Launch on Boot** on and leave **Keep Screen On** on (the
   default). Without Keep Screen On, Fire TV's screensaver would start over the dashboard after 5 minutes, and the
   service only puts the dashboard itself to sleep. Leave Kiosk Mode off, so the rest of the TV stays usable.
4. **The token, once:** the dashboard keeps the token after its first load (in its local storage), so it only has
   to arrive once. To keep it off every command line, write a launcher page into Fully's own folder through
   adb's stdin, open it, then delete it. Any app with storage permission could read the file while it exists, so
   it is deleted straight away:

   ```bash
   F=/sdcard/Android/data/de.ozerov.fully/files/launch.html
   ssh box "sed -n 's/^GYM_API_TOKEN=//p' ~/gym-app/deploy/.env" \
     | awk '{printf "<script>location.replace(\"http://BOX_IP:8090/#token=%s\")</script>\n", $0}' \
     | adb exec-in "sh -c 'cat > $F'"
   adb shell "am start -a android.intent.action.VIEW -t text/html -d file://$F -p de.ozerov.fully; sleep 10; rm $F"
   ```
5. **AirPlay:** Settings → Display & Audio → Apple AirPlay and HomeKit. If that item does nothing, look for a
   system update waiting to install (Device & Software → About → Install Update). On one TV, the AirPlay app it
   shipped with crashed at every start with `<model> is not onboarded` until a system-components update replaced it.
   `adb logcat -d -b all | grep -i airplay` shows this.

## Turning the service on

In the box's `deploy/.env`:

```bash
COMPOSE_PROFILES=tv
GYM_TV_ADDR=TV_IP          # host or host:port (adb's port, 5555 by default)
GYM_TV_MAC=aa:bb:cc:dd:ee:ff
# GYM_TV_IDLE_S=600
# GYM_TV_APP=de.ozerov.fully          # another kiosk app's package
# GYM_TV_WOL_BROADCAST=192.0.2.255    # the LAN's broadcast address; by default the all-ones one, which only
#                                     # leaves through the default route
```

Then make the directory that holds adb's key, owned by GYM_UID: `install -d -m 700 -o GYM_UID -g GYM_GID
/data/gym-app/tv`. Start the service with `docker compose up -d --build tv`. On its first connection the TV asks
to allow the box ("Always allow from this computer"). Until someone accepts, the log says so.

- **Logs:** `docker compose logs -f tv` has one line per action, per change of core's state, and per change of the
  connection.
- **Never sleep:** remove `tv` from COMPOSE_PROFILES and run `docker compose stop tv`. The TV then stays on with
  the dashboard until it's switched off with the remote. When it's switched back on, it shows the home screen;
  open Fully Kiosk from there.
