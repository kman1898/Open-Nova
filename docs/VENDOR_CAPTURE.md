# Learning from NovaStar's own apps (Tools ▸ Vendor Apps)

User, 2026-10-28, for the early alpha going to many testers with different processors: *"what about a tool in it that will
detect LCT, VMP and Unico to diagnose what all they send and receive from there too"*.

Testers already use NovaLCT, VMP and Unico with processors we have never seen. **Tools ▸ Vendor Apps…** lets them hand us
what those apps do, in the same form as Open Nova's own recordings. Code: `tools/vendortap.py` (helper side,
`/api/hw/vendor/*`), `app/js/app-vendor.js` (the window), tests `tools/test_vendortap.py`.

Everything is written to the day's recording folder, **`diagnostics/<YYYY-MM-DD>/vendor/`**, which Help ▸ Report a problem
carries whole (`tools/alpha.py` `SESSION_DIRS`; every file of the last 7 days, no size limit):

| Folder | What |
|---|---|
| `vendor/captures/` | Wireshark / tcpdump files the tester added (kept as they are) + the same decoded as `.nwl` (12 MB parts) |
| `vendor/relay/` | relay sessions as `.nwl` (12 MB parts) |

The `.nwl` files are the recorder's own JSON-lines format (`tools/wirelog.py`). The window's **Recorded ▸ Open** opens one
in Tools ▸ Diagnostics (decoded frames, Wireshark export). WebSocket frames from the relay are the new record kind `ws`
(shown under *Web* in Diagnostics).

Nothing here sends anything of Open Nova's own to a processor except two reads, both recorded like every other call: the
relay's discovery ask (to learn the ports) and, for COEX, one `GET /api/v1/device/hw` (to learn the MAC for the announcement).

## 0a. A processor on the network that a NovaStar program is using: Open Nova steps aside

`tools/netyield.py` (a helper thread: every 0.5 s while a NovaStar program runs on Windows, else every 2.5 s): when a
NovaStar program on this computer (NovaLCT or its MarsServerProvider, Unico, CabinetTool, any other NovaStar program)
holds a TCP connection to a processor on one of NovaStar's ports, Open Nova sends that processor nothing until the
program has let go for 15 s: its idle connection is closed, a read that was running stops at its next frame and its
request answers "busy" (never half a reading taken for dark cabinets), new requests (Monitor, Send, Detect …) are
refused "busy" with the reason, and the Monitor shows "⏸ Paused: NovaLCT is connected to …" and keeps its last reading
(no wall error). Open Nova's own Send / Save that is already running is not cut. The same pause covers:
- **the USB / COM bridge** (`vendortap.BridgeRelay._hold`): while NovaLCT is connected through it, the controller is
  NovaLCT's alone (a "guest" exclusive hold; Open Nova's own requests refused at once); shared again when it disconnects;
- **the network relay** (expert, `Relay._guest`): while a vendor app is connected through it;
- **COEX / Unico** links (HTTP): refused "busy" for a held processor too (coexlink / unicolink).
- **Not the H's own web page** (`hweb`, HTTP port 80). It is another service on the H that NovaLCT doesn't use, so
  Login, Save its files, Record now and the web relay keep working while NovaLCT is connected to the same H (user,
  2026-12-18: "We need to be able to connect to the web UI and LCT at the same time"). `hweb.WEB_HOLDS` names the
  yield sources that would stop it too; none for now.

**Feedback while paused (alpha.16, user 2026-12-18: "I would assume that we would have feedback in our app while LCT is
running"):** Open Nova still sends nothing to a processor NovaLCT holds. Instead:
- **NovaLCT's own traffic is decoded** (`tools/livestate.py`): its writes to the receiving cards' colour block
  (`0x02000000` +0 gamma, +1 brightness, +2..+4 R G B) and the replies to its reads of it, per processor.
  - Fed live by the relay (`vendortap._live`: the network relay and the USB / COM bridge) and by the recorder's live tap
    (netcap).
  - The helper serves it at `GET /api/hw/livestate`. The app polls it every 2 s (`hwLivePoll`).
  - The Screen Settings tab takes the values as the processor's applied ones ("set in NovaLCT"), through the same
    `DRV_LCT.colorOf` a read uses.
  - The Monitor shows "In NovaLCT: brightness 85 % · set 2 s ago".
- **An H with its web login saved:** every 5 s, the screens' brightness through the H's own page read
  (`/api/hw/hweb/brightness` → `/api/screen/readList`, its `brightness` per screen, seen live on an H2). The Monitor shows
  "On the H: 85 % brightness".
While any NovaStar program with a window (or NovaLCT's Mars) runs here, Open Nova also closes each TCP processor
connection right after its request (`novalink.VENDOR_AROUND`), so a one-connection processor (VX1000 …) is free for it
between Open Nova's polls; otherwise Open Nova's kept-open link would make the program's own connect fail unseen.
Why: 2026-12-03 a receiving-card program update in NovaLCT ("In case of the failure of program updating …") failed on a
NovaPro HD at …:5200 while Open Nova's Monitor read the same processor every few seconds; NovaLCT pauses its own
monitoring while it sends, and a VX1000 takes only one connection at a time. Only this computer's programs are seen.
Every change is a recorder mark ("Processor sharing: …"); REPORT.md lists the processors held at the time.

## 0. A controller on USB: automatic

A NovaStar controller on USB (NovaPro HD has no Ethernet) needs nothing from the tester: the helper's USB coordinator
(`tools/usbauto.py`, USB_CAPTURE.md §0) keeps it usable by Open Nova **and** NovaLCT and records what NovaLCT does. With
NovaLCT closed, Open Nova uses the device and arms the bridge (§4: NovaLCT's search finds the controller at 127.0.0.42).
When NovaLCT connects through it, everything is recorded both ways. When NovaLCT doesn't come through within 15 s (or
already had the device), Open Nova lets go of it and USBPcap records it instead (USB_CAPTURE.md); when NovaLCT closes,
Open Nova takes it back. One line says what is happening (Device panel, Add processor, the top of this window); its only
buttons are the two one-time steps **Install USB capture** and **Allow USB recording** (Windows' permission prompt, once
per session). The hand controls below (USB capture, Relay) are under **Advanced** in the window.

## 0b. NovaLCT / VMP / Unico on the network: automatic, passive (`tools/netcap.py`)

User, 2026-11-17: *"we dont want to get in his way at all that is the whole point"*. A tester building a whole show in
NovaLCT must not notice anything. So there is no relay and no second processor entry. Windows' own packet recorder only
listens, the way Wireshark does, and the vendor app talks to the processor directly as always. If recording fails, the
vendor app never notices.

**What the tester does:** nothing, except one click. While NovaLCT, NovaLCT Lite, VMP or Unico is open (their services
UCenter / XCenter don't count: they always run), a line under the processor cards (also in Add processor and at the top of
this window) says *NovaLCT is open · not recorded yet* with **Allow recording**. One click shows Windows' permission prompt
(it names Python: Open Nova's recorder). Answer Yes once per Open Nova start. From then on recording starts and stops by itself
as the apps open and close: *NovaLCT is open · recording (2.1 MB) · saved 14:05*, then *NovaLCT recording saved*. What is
recorded is saved every 2 minutes while it records (`netcap.SAVE_EVERY_S`: the recorder restarts into a new file at once and the
old one is converted after, so the gap is about a second), and for Report a problem: nothing needs closing. If the answer is No,
it isn't asked again until Open Nova starts again. `OPENNOVA_NET_CAPTURE=0` turns it off.

**How (Windows, `pktmon`, Windows 10 2004+ / 11, built in, nothing installed):**
- Only administrators may record. So the helper, which is never elevated, starts `tools/netcap_worker.py` once per session
  through ShellExecute "runas" (pythonw, no window). The worker runs only fixed commands. The helper's control file
  (`%LOCALAPPDATA%\OpenNova\netcap-work\<session>\control.json`) says only on / off / cut / quit. Status goes to
  `worker.json` and `worker.log` in the same folder; the helper copies those logs (never packets) to
  `diagnostics/netcap-work/<session>/` for a report.
- The work folder is on this computer's own disk, out of the Open Nova folder (`netcap.win_work_root`, like the Mac's
  below). Tester PC, 2026-12-18: Open Nova ran from a Nextcloud folder; Nextcloud uploaded the `.etl` files while pktmon
  wrote them and held them open, so they couldn't be removed after conversion (`[WinError 32]`) and the folder grew by
  289 MB in 15 minutes. The finished recordings still go to `diagnostics/<day>/vendor/captures`. The elevated worker
  accepts only a session folder inside a folder named `netcap-work`, neither of them a link or junction, and converts /
  removes files only inside its own work root. Folders an earlier version left in `diagnostics/netcap-work` are left as
  they are (their converted `.pcapng` files are still taken; their `.etl` files are not converted any more).
- On: `pktmon filter add OpenNova<port> -p <port>` for 31 ports. pktmon allows 32 filters and only single ports, no ranges:
  UDP 3800, TCP 5200-5220 (an H uses 5201+ per output slot), Unico 5600 / 8088 / 15200, COEX 54622-54624 / 54700 / 8001 / 9001.
  Then `pktmon start --capture --comp nics --pkt-size 0 -f <run>\nova.etl -s 32 -m multi-file`: whole packets, network
  adapters only (one copy per adapter), a new file every 32 MB.
- Off (the app closed): `pktmon stop`, then `pktmon etl2pcap` for each file, the filters removed, and the `.etl` removed once
  its `.pcapng` is written (it is our own temporary file). The helper moves each `.pcapng` to `diagnostics/<day>/vendor/captures/<time>_NovaLCT_network[_n].pcapng`
  and decodes it next to it into a `.nwl` of the same name (`wirelog.from_capture`).
  - Traffic it doesn't decode (another protocol on a recorded port, TLS, other UDP) is not dropped: each conversation is
    one `flow` record (both ends, packets, bytes, first / last time, its first 64 bytes), and non-IPv4 packets are counted
    in one note. The bytes themselves are in the `.pcapng`.
  - Every record carries `app`: the program on this computer, from Windows' connection table (iphlpapi, sampled while
    recording). Open Nova's own traffic to the same processor is marked `Open Nova`.
  - The same IP packet logged twice (pktmon) counts once.
  - The first record names the programs and their local ports.
- Report a problem while recording: `cut` (stop, convert, start again: a second or so without recording) so what was
  recorded so far is in the report. The recording goes on.
- Never left running:
  - The worker holds a handle to the helper's process; when the helper ends (Open Nova closed or crashed) it stops pktmon,
    removes its filters, converts, and exits.
  - At start it looks at `pktmon status`. Its own recording from a crashed session (the log file is in `netcap-work`) is
    stopped, and converted when it is in the work folder (an earlier version's in diagnostics: stopped only). Anyone else's: state *busy*, nothing touched, no filter changed.
  - Leftover `.etl` / `.pcapng` files are picked up by the next session, converted beside the new recording. One that can't
    be converted twice stays where it is with a `<name>.etl.txt` note; it is never removed.
- One recording stops by itself at 4000 MB, counted across its 2-minute saves (Allow recording starts a new count).

**Live feedback while NovaLCT holds a processor (`tools/livetap.py` → `tools/livestate.py`, 2026-12-18):** Open Nova
sends a held processor nothing (§0a), so the app's feedback comes from what NovaLCT itself says to it. While the recorder
records (a NovaStar program open, or Record now), the helper follows the recorder's files as they grow (every 0.3 s),
puts each TCP direction of NovaLCT's ports 5200-5232 back in order (a retransmission counted once, a segment that overtook
another waits for it up to 0.5 s, then the gap is skipped) and feeds the frames to `livestate` (brightness, gamma, colour
temperature: written by NovaLCT, or read back). Open Nova's own connections are left out (by local port). Nothing is sent.
- **macOS [I]:** the tcpdump files themselves (`-U`: written packet by packet; `-C` rotation and the next run after a save
  are followed).
- **Windows:** pktmon's files are readable only once converted (every 2 minutes), so the elevated worker also keeps a
  **live tap**: a raw socket (`SIO_RCVALL`) that only listens, on each adapter that reaches a processor the helper knows,
  and writes only TCP 5200-5232 packets of those processors to `%LOCALAPPDATA%\OpenNova\netcap-work\<session>\live<N>.pcap` (raw IP, 4 MB each,
  the last two kept, removed when the recording stops). No new prompt: it is the same worker. If the socket can't be had,
  `worker.log` / `worker.json` (`live`: state, error, packets tx / rx) say why and pktmon records as always.
  [I] on a real PC: that outgoing packets (NovaLCT's writes) are heard as well as incoming ones (`live.packets.tx`), and
  that Windows' firewall doesn't hold back incoming packets or ask. The first second or two of a connection to a
  processor not seen before is missed (its address comes from the connection table, every 2.5 s).
- Tested (`test_netcap.py` t_live_*): a file followed in pieces (a header and a record cut short, rotation, a file moved
  away), TCP order (a segment early, a retransmission, a gap), IPv6, Open Nova's own connection, the live tap's filter and
  files, the tap with a stand-in socket, the real worker (its raw socket refused without elevation: logged, recording on),
  the Mac's stand-in tcpdump. Not tested: the real `SIO_RCVALL` socket (needs an administrator).

**VMP + COEX (e.g. an MX40 Pro):**
- The recording starts when VMP's own window process `VMP.exe` runs. Its service `VMP_XCenter.exe` and the offline
  `NeoController.exe` run all the time and don't start one. Once it runs, it records everything on the COEX ports, the
  service's traffic included (tagged `XCenter`).
- UDP 54622-54624 (the controllers' announcements, decoded as `proto: coex`) and 54700 (backup discovery).
- TCP 8001: VMP's REST calls and WebSocket, decoded whole: each request with its answer and both bodies (passwords /
  tokens masked, as in the relay), then the WebSocket frames. Open Nova's own calls in the same capture are marked `ours`.
- TCP 9001 is HTTPS. It is recorded (in the `.pcapng`) but **encrypted**: nothing of it can be read or decoded.
- Tested with a stand-in pktmon in `test_netcap.py` t_vmp:
  - the service alone doesn't start a recording, `VMP.exe` does;
  - the COEX filters are set;
  - the announcement is decoded once (it was logged twice);
  - `GET /api/v1/device/hw` on 8001 and its `200` are decoded and tagged `VMP`;
  - 9001 gives no records.

**macOS [I] untested:** `osascript … with administrator privileges` (the tester types their own password once per start)
runs the same worker as root. It runs one `tcpdump -i <en*/bridge*> -s 0 -U -C 32 -Z <user>` per interface with the same
ports, and the files are kept as `.pcap`. Records aren't tagged with the program there. **Linux:** off (NovaStar's apps
don't run there).

**Limits / to confirm on a real tester PC:**
- pktmon's real `status` wording and multi-file names (parsed loosely: `Log file:`, every `*.etl` in the run folder).
- Whether `--comp nics` sees the vendor app's traffic on every adapter type (USB Ethernet, Wi-Fi, VPN).
- How long `etl2pcap` takes on a long session.
- That the UAC prompt names Python.
- Loopback traffic isn't seen by pktmon: a vendor app talking to a simulator on the same PC isn't recorded. Real
  processors are.
- A long show build goes into Report a problem whole (no size limit); Send report uploads it.
- USB recording (USBPcap, §0) has its own one-time **Allow USB recording**: two different recorders, two prompts.

Tests: `tools/test_netcap.py`. The real worker runs against a stand-in pktmon and a fake world. No UAC, no real pktmon.

## 0c. The H's own web page: everything it does, recorded (2026-12-17)

The H series serve their own web page, which Open Nova is to replace one day. Hardware card of an H ▸ **Web page…** (or Tools ▸
Vendor apps ▸ H web page):
- **Record now** (`netcap` `net-record`): everything to and from that H, on every port, with only a browser open; Open Nova
  only listens. Asks for the computer's permission at each start. Use the page in a private window on the same computer, or
  reload it with Cmd / Ctrl + Shift + R, so its scripts and login are in the recording. Saved as
  `vendor/captures/<time>_H_web_page_network….pcap(ng)` + `.nwl`; `…_whole.nwl` at Stop is the whole recording in one.
  macOS: the recorder works in `~/Library/Application Support/OpenNova/netcap-work`, the finished files are moved here.
  [I] not yet run on a real Mac.
- **Use the relay** (`vendortap` kind `hweb`): without the recorder. The page opens at an address on this computer
  (80, else 8880-8883 → the H's 80; its WebSocket on 8080) and is recorded on the way, unchanged.
- **Save its files** (`hweb.pages`): the page's own scripts (GET only, nothing under /api, no login) in `vendor/web/`.
- **Not recorded yet** (`tools/hwebmap.py`, `tools/hweb_api.json`): the known functions the recordings don't hold so far; ⚠ = restarts
  or erases.

These recordings are never cleaned up. Logins and tokens are hidden in the `.nwl`. A raw `.pcap` holds the login in a form
anyone can turn back: it stays on this computer (or wherever its folder is synced to) and is left out of problem reports,
with a note.

## 1. Detect (read-only)

What is installed and running, the version, and whom it talks to.

| Platform | Installed | Running | Talks to |
|---|---|---|---|
| Windows | registry Uninstall keys (HKLM, WOW6432Node, HKCU), services (`HKLM\SYSTEM\CurrentControlSet\Services\*\ImagePath` + `sc query`), executables under `%ProgramFiles%\Nova Star`, `%ProgramFiles(x86)%\Nova Star`, `%APPDATA%\Nova Star`, `%ProgramFiles%\UCenter` | `tasklist /FO CSV /NH` | `netstat -ano` (TCP to other computers + listening ports, by PID) |
| macOS [I] | `/Applications`, `~/Applications` bundles (Info.plist version) | `ps -axo pid=,comm=` | `lsof -nP -i` |
| Linux | — (NovaStar's apps don't run there) | | |

Version: the installed-programs entry (NovaLCT and VMP only carry it in the name, `NovaLCT V5.9.2`), else the executable's
own version resource (read in Python, no tools). Go programs (UCenter, XCenter, NeoController) carry none.

Apps known: NovaLCT, NovaLCT Lite, MarsServerProvider, NovaLCT monitoring (LCT_XCenter, MonitorDaemon), VMP, XCenter,
NeoController, Unico, UCenter, UServer. Seen on the VM (2026-10-28): NovaLCT 5.9.2 and Lite 5.6.2 (per user, `%APPDATA%`),
MarsServerProvider 3.1.1912.1001, VMP 1.5.1, Unico 2.8.0; services UCenter (`C:\Program Files\UCenter\ucenter\ucenter_win.exe`)
and VMPXCenter running. The report's REPORT.md gets a "NovaStar apps on this computer" table and `vendor/apps.json`.

## 2. The vendor apps' logs (in every report)

Every Help ▸ Report a problem carries them (since 2026-12-03; until then a **NovaStar apps' logs** tick box, off by
default). Collected at report time, not copied anywhere first: files changed in the **last 7 days** (`alpha.REPORT_DAYS`),
newest first, **every file whole**; `.gz` rotations unpacked, UTF-16 read as text. (A size-capped report, tests only:
the last 4 MB of each, whole lines, 40 MB in all.)
`vendor/logs/INDEX.md` lists every file with what was cut or left out. Scrubbed (`vendortap.scrub`, then the report's own
scrub): `"password":"…"`, `password=…`, `Token:…`, `Authorization: Bearer …`, licence / serial / activation keys,
session ids, cookies, and prose like UCenter's `token store successful:<token>`.

Log folders (real paths on the VM, 2026-10-28):

| App | Folder | Notes |
|---|---|---|
| NovaLCT | `%APPDATA%\NovaLCT 2012\Config\LogInfo` | `LCT\LCT.log`, `Monitor\Monitor.log*` (10 MB rotations), `MarsServer\Mars.log` |
| NovaLCT | `%APPDATA%\Nova Star\NovaLCT\Bin\Log` | `<date>\MonitorDaemon.log`, brightness tool logs |
| NovaLCT | `%APPDATA%\LCT_XCenter\log` | `xcenter.log`, `fiber.log`, daily `fiber-*.log.gz` |
| NovaLCT | `%ProgramData%\XCenter\log` | `marsproxy\marsproxy.log` (100 MB here: only its end goes in) |
| NovaLCT Lite | `%APPDATA%\Nova Star\NovaLCT Lite\Bin\Log` | |
| VMP | `%APPDATA%\NovaStar\VMP\log` | `vmp.log` (76 MB here) |
| VMP | `%ProgramData%\VMP_XCenter\log` | `xcenter.log`, `xcenter_panic.log`, `fiber.log` |
| VMP | `%APPDATA%\VMP\xserver140\<n>\userdata\log` | the offline controllers (NeoController): `controller\controller.log`, `ncp.log`, `fiber.log` |
| VMP | `%ProgramFiles(x86)%\Nova Star\Coex VMP\Bin\Log` | empty here |
| Unico | `%ProgramData%\Unico\log` | `ucenter\ucenter.log` (logs the device login JSON: scrubbed), `unico\logs\*`, `userver\<sn>\*.log.gz` |
| Unico | `%APPDATA%\Unico\logs` | empty here |
| Test tool | `%APPDATA%\NovaStar\testtool\log` | |
| macOS [I] | `~/Library/Logs/{Unico,VMP}`, `~/Library/Application Support/{Unico/logs,UCenter/log,NovaStar/VMP/log,VMP_XCenter/log}` | guesses until a tester's Mac shows the real ones |

## 3. Wireshark capture (guided)

The window shows which tools are here (Windows: Wireshark / dumpcap / tshark under Program Files, Npcap and whether it is
restricted to administrators; macOS: Wireshark.app, `/usr/sbin/tcpdump`, whether `/dev/bpf*` is readable / ChmodBPF is
installed), the capture filter and the steps.

| Family | Capture filter |
|---|---|
| NovaLCT (TG) | `udp port 3800 or tcp portrange 5200-5232` (discovery 3800; 5200, H series 5201+) |
| Unico | `udp port 5600 or tcp port 8088 or tcp port 15200` (discovery, REST + WebSocket, central control) |
| VMP / COEX | `udp portrange 54622-54624 or udp port 54700 or tcp port 8001 or tcp port 9001` (announcements, backup discovery, REST + WS, HTTPS) |
| One processor | `host <IP>` — everything with it: the best choice for a model or feature nobody has captured |

Steps (Windows): install Wireshark with Npcap → pick the adapter that reaches the processor (loopback adapter when the vendor
app and a simulator are both on this computer) → paste the filter, start → do one thing in the vendor app → stop, File ▸
Save As .pcapng → **Add capture…**. macOS also: `sudo tcpdump -i en0 -w ~/Desktop/nova.pcap '<filter>'` (the tester types
their own password).

**Add capture…** sends the file to the helper (`/api/hw/vendor/import`, up to 300 MB): the original is kept unchanged in
`vendor/captures/` and decoded by `wirelog.from_capture` (NovaLCT frames on any TCP port with round-trip times, echoes,
discovery on 3800 / 5600 / 54622, HTTP whole with each request paired with its answer, WebSocket frames; until 2026-12
only the HTTP request / status lines were decoded). Everything else shows as `flow` records, one per TCP conversation /
UDP pair / other IP protocol (ends, packets, bytes, first / last time, the first 64 bytes), plus one note counting
packets that aren't IPv4 (IPv6, ARP …): nothing in a capture disappears without a trace. A body or header set the same as the last one of the same call is
written once; the repeats hold `{n, same: <seq>}` (VMP polls the same answers every few seconds), and Export to
Wireshark writes each one out whole again. The original goes into the report **as it is, not scrubbed**: a vendor app's login (Unico's
default `MTIzNDU2`) can be in it.

**Start here** (only when dumpcap is installed): `dumpcap -i <adapter> -f <filter> -w vendor/captures/<time>_live.pcapng -q
-a duration:<min> -a filesize:200000`, as the user, never elevated. When it stops at once with a permission error (Npcap
"admin only", no BPF access) the window says so and the steps are the way. **Stop** ends it and imports the file.

## 4. Relay (experimental — needs a live check)

Open Nova stands in for the processor: the vendor app finds and connects to the **relay address**, every byte goes on to the
real processor **unchanged** and the answers come back unchanged. Both directions are recorded into `vendor/relay/`
(bytes are passed on first, recorded after: a recorder problem never touches the traffic). The relay address is a
`127.x` address on this computer (default `127.0.0.42` on Windows / Linux, `127.0.0.1` on macOS, which has only that one) when
the vendor app runs here, or this computer's address on a second network adapter when the vendor app runs on another computer.

| Family | How the vendor app finds the relay | Relayed |
|---|---|---|
| NovaLCT | Its loopback search (`rqProMI:` to UDP 3800, seen by FakeProcessor's `--devices`) is passed to the processor; the processor's own `rpProMI…` answer goes back from the relay address. Ports: the ones the answer names (5200, H series `H_SUB_CARD` 5201+), listened on at the relay address, so the answer needs no change | TCP, TG frames recorded as `tg` / `echo` / `junk` with round-trip times |
| Unico | UCenter's loopback search (NOVA frame to 127.0.0.1:5600 from :54309) is passed on, the device's NOVA answer returned from the relay address; the HTTP / WebSocket port it names is listened on there | HTTP calls (`http`, request paired with answer, chunked bodies joined) and WebSocket frames (`ws`, NOVA frames decoded, every frame incl. pings) |
| VMP / COEX | XCenter is told about `<relay>:8001` every 2 s in the controllers' own announcement format (`{"data":[{"apiPort","mac",…}]}` to 127.0.0.1:54622/54623; to the broadcast address on 54622-54624 for a NIC address) | HTTP + WebSocket as Unico |
| NovaLCT → **USB / COM** controller (e.g. NovaPro HD, USB only) | Processor field: `USB` (= `usb:`, the first NovaStar USB device 0483:5720), `usb:0483:5720@<location>`, `COM3` / `serial:COM3[@baud]` or `/dev/cu.…`. There is no network answer to pass on, so **the relay makes NovaLCT's answer itself**: `rpProMI:<model> (USB via Open Nova relay)`, the model from Open Nova's own ModelID read (sender 0, `0x00000002`, 2 B, as `probe_usb`; name from `app/hwsend.js`). No `H_SUB_CARD`, so NovaLCT uses one link on TCP 5200 at the relay address. Recorded as a `udp` record with `made: "relay"` | NovaLCT's TCP stream is split into TG frames (`TgSide`, frames cut anywhere); each request goes over Open Nova's own link (`novalink.open_link` → `UsbLink` with LCT's USBC blocks / `SerialLink`) in NovaLCT's order, the reply goes back with NovaLCT's serial number (the link numbers its own, as the proxy port does). Recorded as the TCP relay records: `tg` both ways with round-trip times, `junk`, `conn`; a request with no reply within 2 s (`replyWait`) = an `err` record and no reply to NovaLCT (as on the wire). The USB wrapper itself (USBC / USBS blocks) is in the helper's own recording (`usb` records, link `usb:…`) |

Recordings are whole, as the recorder's own (docs/DIAGNOSTICS.md): every body, header, frame, datagram and stray byte;
UTF-8 bodies as text, others base64, over 4 MB in `diagnostics/<day>/bodies/`. They never hold a login: passwords, tokens
and `Authorization` values are hidden in what is recorded (the bytes passed on are untouched). Open Nova's own discovery ignores a running relay's address (`vendortap.relayed`), so the app
doesn't take the relay for a processor of its own.

**Limits (say so to testers):**
- The vendor app may **still find the real processor** directly: NovaLCT, UCenter and XCenter search every adapter. Then it
  lists two (same name / SN, different address). Use the one at the relay address; if the app merges or flips between
  them (Unico is known to flip between two addresses for one SN, FakeUServer §20), the relay needs the vendor app on another
  computer / adapter that only reaches the relay.
- NovaLCT connects to **every** processor it finds: with both listed, the real one gets two connections (direct + relay). A
  processor that takes one connection only refuses the second.
- What the vendor app sends is sent: Open Nova's alpha read-only lock covers Open Nova's own writes, not the vendor app's.
- Searches through the relay need UDP 3800 / 5600 free for a shared bind on this computer; when they aren't, the relay
  still forwards TCP and the vendor app needs "connect by IP" (or the relay address typed in).
- NovaLCT's TG ports must be 4-digit (LCT's own rule), so the relay can't move them: it listens on the same port numbers at
  the relay address.
- Not seen with a real vendor app yet (on the VM NovaLCT / Unico / VMP need elevation, which the test can't drive).

**USB / COM bridge — one owner, and its limits:**
- While the bridge runs, **Open Nova holds the device** (opened at Start, kept until Stop; Open Nova's own requests share
  the same link). If NovaLCT (or anything) already holds it, Start fails and says so: *close NovaLCT, start the relay, then
  open NovaLCT again*. NovaLCT also scans USB by itself every 30 s; its own attempt on the device should simply fail while
  the relay holds it, so the device is reached only through the relay. At Stop the device is let go at once (unless Open
  Nova itself is using it), so NovaLCT can take it again.
- Bytes from NovaLCT that aren't a request frame (stray bytes, a bad checksum, a reply-type `AA 55` frame) are recorded as
  `junk` with a note and **not sent**: USB carries one whole frame per USBC block (the link sets the frame's serial and
  sum), so there is no safe way to pass loose bytes through. Over TCP they would have gone on unchanged.
- One request at a time, in NovaLCT's order (LCT itself waits for each reply, HW_PROTOCOL.md §2.4). An Open Nova Send /
  Save holding the device makes NovaLCT's requests wait up to 3 s, then they aren't passed on (recorded, counted as
  `refused`).
- Whether NovaLCT accepts a **USB-only model found over the network** at all is the open question: it normally reaches
  a NovaPro HD over USB only. The made answer and the ModelID both say what the controller is; LCT may still decide by
  the model that it can't be an Ethernet device.

## 5. Tested (2026-10-28, fakes only, nothing real)

`python -I -X utf8 tools/test_vendortap.py` (all pass): parsing (tasklist, netstat, ps, lsof, dumpcap -D, versions from names
and PE resources, app matching incl. another vendor's "VMP"), scrubbing (7 forms, and what must stay), logs (days, per-file
tail with whole lines, total cap with "left out", .gz, UTF-16, INDEX), pcap import into `vendor/captures/` (+ original, opens
in Diagnostics), a stand-in dumpcap (interfaces, admin-only refusal, start / stop / import), and the relay byte for byte:
- **NovaLCT** against a stand-in TG processor on 127.0.0.5: ports learned from `H_SUB_CARD`, loopback search answered from
  127.0.0.42 with the processor's own bytes, frames split at odd places + stray bytes + an H-style echo: both sides got exactly
  the other's bytes; 3 requests / 3 replies with RTT, the echo, the junk, discovery and the connection recorded; the file
  loads in Diagnostics and exports to .pcap.
- **Unico** against a stand-in (NOVA discovery, login POST, chunked GET, WebSocket upgrade, binary NOVA push, ping / pong,
  masked client frames): byte for byte both ways; 3 calls paired; push decoded (tag 327936); no password / token in the file.
- **COEX**: the announcement from 127.0.0.42 (`apiPort`, MAC, authType 0); HTTP both ways unchanged.

Also by hand: NovaLCT relay against **FakeProcessor** (C#, MCTRL4K preset): search through the relay answered
`rpProMI:FakeProcessor` from 127.0.0.42; ModelID / sender parameters / receiving-card reads / a missing second sender:
same answers via the relay as direct. Unico relay against **FakeUServer** persona vx2000pro-b: NOVA search answered via
the relay, login + node/detail + node/ethernet + screen/list-detail identical via relay and direct, WebSocket upgrade and
the persona's pings recorded, the password hidden. The app window on a test server: detection of the VM's apps, a relay
started from the window (an LCT-like client found it and read through it), Stop, Add capture of its .pcap export, Open in
Diagnostics; problem report with and without the vendor logs.

- **USB / COM bridge** (`BridgeRelay`) against a stand-in link (same interface as `novalink.open_link`'s handle; no
  driver, no hardware): the device opened and held at start under the link layer's own name (`usb:` → `usb:0483:5720@1-3`),
  ModelID 0x6101 → "NovaPro HD" in the made answer (from 127.0.0.42, recorded with `made: "relay"`); frames split at odd
  places + stray bytes + a reply-type frame: the controller got only the 5 whole requests, in order, unchanged but for the
  link's serial; NovaLCT got the replies with its own serials; a silent request (timeout, `err`) and one refused while
  "a send" held the device (`LinkBusy`) got no reply and the next ones still did; 8 requests in one TCP write over a COM
  target, answered in order; opening refused when the device is held elsewhere (the plain message); Stop lets the device
  go (`close_links`); the recording loads in Diagnostics and exports to .pcap. Also against the real `novalink` with
  nothing plugged in: `serial:COM250` and `usb:` refused with the reason.

## 6. Needs a live check
- Each relay with the real vendor app: does NovaLCT / UCenter / XCenter list the relay entry, use it, and work normally
  through it? What happens with the real processor also visible (two entries, flip-flop)?
- USB bridge with NovaLCT + a NovaPro HD on the tester's PC: does NovaLCT accept a USB-only model found over the network
  (and its made `rpProMI:` answer)? Does NovaLCT's own USB attempt fail cleanly while Open Nova holds the device (with
  NovaLCT's `libusb0` driver: is a second open / claim refused, or could both talk to it)? Is 2 s enough per reply (large
  reads, a Save)? Does the NovaPro HD answer the ModelID read the same over USB as LCT's handshake expects?
- macOS: app bundle names, log folders, `lsof` without admin, `tcpdump` / ChmodBPF permissions.
- dumpcap with a real Npcap (not on the VM): interface names, whether non-admin capture works out of the box.
- Big real logs on a tester's machine: time to collect (40 MB took ~14 s here with 30 days; 3 days is the default).
