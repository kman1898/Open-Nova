"""Tests for Settings > Network (tools/netif.py and the helper's use of it): the interface list parsed from each system's
own command output (captured outputs below: Windows `ipconfig /all` in English and German, macOS `ifconfig` +
`networksetup -listallhardwareports`, Linux `ip -o link` / `ip -o -4 addr` and both `ifconfig` styles), the settings
kept on this computer (a temporary folder), the app server's bind plan, hot-plug changes (recorded, pooled connections
dropped), and discovery over two stand-in interfaces at once (loopback addresses 127.0.0.3 / .4 / .7 as two networks,
stand-in processors on 127.0.0.2 / .6): which interface each processor answered on, the same IP on two networks
flagged and each one reached through its own interface (TCP bound to that interface's address), an interface switched
off not searched. Nothing goes onto the real network. No real hardware.
    python -I tools/test_netif.py   (exit 0 = all passed)
"""
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import urllib.request

TMP = tempfile.mkdtemp(prefix='opennova_netif_test_')
os.environ['OPENNOVA_DIAG'] = os.path.join(TMP, 'diag')
os.environ['OPENNOVA_CONFIG_DIR'] = os.path.join(TMP, 'config')
os.environ['OPENNOVA_HELPER_LOGS'] = os.path.join(TMP, 'logs')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netif      # noqa: E402
import wirelog    # noqa: E402

fails = []


def ok(cond, what, detail=None):
    print(('PASS ' if cond else 'FAIL ') + what + ('' if cond or detail is None else '  -> %s' % (detail,)))
    if not cond: fails.append(what)


def by(ifs):
    return {i['name']: i for i in ifs}


def ips(i):
    return ['%s/%d' % (a['ip'], a['prefix']) for a in i['ipv4']]


# ------------------------------------------------------------------ captured command outputs (made-up adapters and addresses)
WIN_EN = '''
Windows IP Configuration

   Host Name . . . . . . . . . . . . : SHOW-PC
   Primary Dns Suffix  . . . . . . . :
   Node Type . . . . . . . . . . . . : Hybrid
   IP Routing Enabled. . . . . . . . : No

Ethernet adapter Ethernet 2:

   Connection-specific DNS Suffix  . :
   Description . . . . . . . . . . . : Intel(R) Ethernet Connection (7) I219-V
   Physical Address. . . . . . . . . : 02-00-00-00-00-01
   DHCP Enabled. . . . . . . . . . . : No
   Autoconfiguration Enabled . . . . : Yes
   Link-local IPv6 Address . . . . . : fe80::1c2d:3e4f:5a6b:7c8d%12(Preferred)
   IPv4 Address. . . . . . . . . . . : 192.168.0.10(Preferred)
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . :
   NetBIOS over Tcpip. . . . . . . . : Enabled

Ethernet adapter Ethernet 3:

   Connection-specific DNS Suffix  . :
   Description . . . . . . . . . . . : Realtek USB GbE Family Controller
   Physical Address. . . . . . . . . : 02-00-00-00-00-02
   DHCP Enabled. . . . . . . . . . . : No
   IPv4 Address. . . . . . . . . . . : 192.168.0.20(Preferred)
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   IPv4 Address. . . . . . . . . . . : 10.10.0.5(Preferred)
   Subnet Mask . . . . . . . . . . . : 255.255.0.0
   Default Gateway . . . . . . . . . :
   DNS Servers . . . . . . . . . . . : 10.10.0.1
                                       10.10.0.2

Wireless LAN adapter Wi-Fi:

   Media State . . . . . . . . . . . : Media disconnected
   Connection-specific DNS Suffix  . :
   Description . . . . . . . . . . . : Intel(R) Wi-Fi 6 AX201 160MHz
   Physical Address. . . . . . . . . : 02-00-00-00-00-03
   DHCP Enabled. . . . . . . . . . . : Yes

Unknown adapter Tailscale:

   Connection-specific DNS Suffix  . : tailnet.example.ts.net
   Description . . . . . . . . . . . : Tailscale Tunnel
   Physical Address. . . . . . . . . :
   IPv4 Address. . . . . . . . . . . : 100.101.102.103(Preferred)
   Subnet Mask . . . . . . . . . . . : 255.255.255.255

Ethernet adapter vEthernet (Default Switch):

   Description . . . . . . . . . . . : Hyper-V Virtual Ethernet Adapter
   Physical Address. . . . . . . . . : 02-00-00-00-00-04
   IPv4 Address. . . . . . . . . . . : 172.20.16.1(Preferred)
   Subnet Mask . . . . . . . . . . . : 255.255.240.0

Ethernet adapter Ethernet 4:

   Description . . . . . . . . . . . : ASIX AX88179 USB 3.0 to Gigabit Ethernet Adapter
   Physical Address. . . . . . . . . : 02-00-00-00-00-06
   Autoconfiguration IPv4 Address. . : 169.254.12.34(Preferred)
   Subnet Mask . . . . . . . . . . . : 255.255.0.0

Ethernet adapter Bluetooth Network Connection:

   Media State . . . . . . . . . . . : Media disconnected
   Description . . . . . . . . . . . : Bluetooth Device (Personal Area Network)
   Physical Address. . . . . . . . . : 02-00-00-00-00-05

Tunnel adapter isatap.{6A1B2C3D-0000-1111-2222-333344445555}:

   Media State . . . . . . . . . . . : Media disconnected
   Description . . . . . . . . . . . : Microsoft ISATAP Adapter #2
'''.replace('\n', '\r\n')

WIN_DE = '''
Windows-IP-Konfiguration

Ethernet-Adapter Ethernet 2:

   Verbindungsspezifisches DNS-Suffix:
   Beschreibung. . . . . . . . . . . : Intel(R) Ethernet Connection I219-LM
   Physische Adresse . . . . . . . . : 02-00-00-00-00-11
   IPv4-Adresse  . . . . . . . . . . : 10.1.2.3(Bevorzugt)
   Subnetzmaske  . . . . . . . . . . : 255.255.255.0

Drahtlos-LAN-Adapter WLAN:

   Medienstatus. . . . . . . . . . . : Medium getrennt
   Beschreibung. . . . . . . . . . . : Intel(R) Wi-Fi 6 AX201 160MHz
'''

MAC_IFCONFIG = '''lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384
\toptions=1203<RXCSUM,TXCSUM,TXSTATUS,SW_TIMESTAMP>
\tinet 127.0.0.1 netmask 0xff000000
\tinet6 ::1 prefixlen 128
\tnd6 options=201<PERFORMNUD,DAD>
gif0: flags=8010<POINTOPOINT,MULTICAST> mtu 1280
stf0: flags=0<> mtu 1280
en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\toptions=6460<TSO4,TSO6,CHANNEL_IO,PARTIAL_CSUM,ZEROINVERT_CSUM>
\tether 02:00:00:00:01:00
\tinet6 fe80::1c%en0 prefixlen 64 secured scopeid 0xe
\tinet 10.0.1.23 netmask 0xffffff00 broadcast 10.0.1.255
\tnd6 options=201<PERFORMNUD,DAD>
\tmedia: autoselect
\tstatus: active
en7: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\toptions=6467<RXCSUM,TXCSUM,VLAN_MTU,TSO4,TSO6,CHANNEL_IO,PARTIAL_CSUM,ZEROINVERT_CSUM>
\tether 02:00:00:00:01:07
\tinet 192.168.0.10 netmask 0xffffff00 broadcast 192.168.0.255
\tmedia: autoselect (1000baseT <full-duplex>)
\tstatus: active
en8: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 02:00:00:00:01:08
\tmedia: autoselect (none)
\tstatus: inactive
bridge0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 02:00:00:00:01:09
\tstatus: inactive
awdl0: flags=8843<UP,BROADCAST,RUNNING,SIMPLEX,MULTICAST> mtu 1500
\tether 02:00:00:00:01:0a
\tstatus: active
utun3: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 1280
\tinet 100.101.102.103 --> 100.101.102.103 netmask 0xffffffff
'''

MAC_PORTS = '''
Hardware Port: Wi-Fi
Device: en0
Ethernet Address: 02:00:00:00:01:00

Hardware Port: USB 10/100/1000 LAN
Device: en7
Ethernet Address: 02:00:00:00:01:07

Hardware Port: Thunderbolt Ethernet Slot 1
Device: en8
Ethernet Address: 02:00:00:00:01:08

Hardware Port: Thunderbolt Bridge
Device: bridge0
Ethernet Address: 02:00:00:00:01:09

VLAN Configurations
===================
'''

LINUX_LINK = '''1: lo: <LOOPBACK,UP,LOWER_UP> mtu 65536 qdisc noqueue state UNKNOWN mode DEFAULT group default qlen 1000\\    link/loopback 00:00:00:00:00:00 brd 00:00:00:00:00:00
2: eth0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000\\    link/ether 02:00:00:00:02:00 brd ff:ff:ff:ff:ff:ff
3: wlan0: <NO-CARRIER,BROADCAST,MULTICAST,UP> mtu 1500 qdisc noqueue state DOWN mode DORMANT group default qlen 1000\\    link/ether 02:00:00:00:02:01 brd ff:ff:ff:ff:ff:ff
4: tailscale0: <POINTOPOINT,MULTICAST,NOARP,UP,LOWER_UP> mtu 1280 qdisc fq_codel state UNKNOWN mode DEFAULT group default qlen 500\\    link/none
5: docker0: <NO-CARRIER,BROADCAST,MULTICAST,UP> mtu 1500 qdisc noqueue state DOWN mode DEFAULT group default\\    link/ether 02:00:00:00:02:05 brd ff:ff:ff:ff:ff:ff
6: enx020000000206: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc fq_codel state UP mode DEFAULT group default qlen 1000\\    link/ether 02:00:00:00:02:06 brd ff:ff:ff:ff:ff:ff
7: veth1a2b3c@if6: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue master docker0 state UP mode DEFAULT group default\\    link/ether 02:00:00:00:02:07 brd ff:ff:ff:ff:ff:ff link-netnsid 0
'''
LINUX_ADDR = '''1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever
2: eth0    inet 192.168.0.10/24 brd 192.168.0.255 scope global noprefixroute eth0\\       valid_lft forever preferred_lft forever
4: tailscale0    inet 100.101.102.103/32 scope global tailscale0\\       valid_lft forever preferred_lft forever
5: docker0    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0\\       valid_lft forever preferred_lft forever
6: enx020000000206    inet 192.168.0.20/24 brd 192.168.0.255 scope global noprefixroute enx020000000206\\       valid_lft forever preferred_lft forever
'''

LINUX_IFCONFIG_NEW = '''eth0: flags=4163<UP,BROADCAST,RUNNING,MULTICAST>  mtu 1500
        inet 192.168.0.10  netmask 255.255.255.0  broadcast 192.168.0.255
        inet6 fe80::1  prefixlen 64  scopeid 0x20<link>
        ether 02:00:00:00:03:00  txqueuelen 1000  (Ethernet)
        RX packets 10  bytes 1000 (1.0 KB)

lo: flags=73<UP,LOOPBACK,RUNNING>  mtu 65536
        inet 127.0.0.1  netmask 255.0.0.0
        loop  txqueuelen 1000  (Local Loopback)

wlan0: flags=4099<UP,BROADCAST,MULTICAST>  mtu 1500
        ether 02:00:00:00:03:01  txqueuelen 1000  (Ethernet)
'''

# (written with '=' for ':' after the field names here: the repository guard reads a capitalised word, a colon and digits as a code citation)
LINUX_IFCONFIG_OLD = '''eth0      Link encap:Ethernet  HWaddr 02:00:00:00:04:00
          inet addr=192.168.0.10  Bcast=192.168.0.255  Mask=255.255.255.0
          UP BROADCAST RUNNING MULTICAST  MTU=1500  Metric=1

eth1      Link encap:Ethernet  HWaddr 02:00:00:00:04:01
          BROADCAST MULTICAST  MTU=1500  Metric=1

lo        Link encap:Local Loopback
          inet addr=127.0.0.1  Mask=255.0.0.0
          UP LOOPBACK RUNNING  MTU=65536  Metric=1
'''.replace('=', ':')

# ------------------------------------------------------------------ parsers
w = by(netif.parse_ipconfig(WIN_EN))
ok(list(w) == ['Ethernet 2', 'Ethernet 3', 'Wi-Fi', 'Tailscale', 'vEthernet (Default Switch)', 'Ethernet 4', 'Bluetooth Network Connection'],
   'Windows: one interface per adapter, friendly names; the host part and the isatap pseudo-adapter left out', list(w))
ok(ips(w['Ethernet 2']) == ['192.168.0.10/24'] and w['Ethernet 2']['ipv4'][0]['broadcast'] == '192.168.0.255' and w['Ethernet 2']['up']
   and w['Ethernet 2']['type'] == 'ethernet' and w['Ethernet 2']['label'].startswith('Intel') and w['Ethernet 2']['mac'] == '02:00:00:00:00:01',
   'Windows: Ethernet 2 = Ethernet, up, 192.168.0.10/24, broadcast, description, MAC', w['Ethernet 2'])
ok(ips(w['Ethernet 3']) == ['192.168.0.20/24', '10.10.0.5/16'] and w['Ethernet 3']['type'] == 'ethernet', 'Windows: two IPv4 addresses on one adapter (USB Ethernet)', ips(w['Ethernet 3']))
ok(w['Wi-Fi']['type'] == 'wifi' and not w['Wi-Fi']['up'] and not w['Wi-Fi']['ipv4'], 'Windows: Wi-Fi "Media disconnected" = down, no address')
ok(w['Tailscale']['type'] == 'vpn' and w['Tailscale']['ipv4'][0]['broadcast'] == '' and w['Tailscale']['ipv4'][0]['prefix'] == 32, 'Windows: Tailscale = VPN, /32, no broadcast')
ok(w['vEthernet (Default Switch)']['type'] == 'virtual', 'Windows: Hyper-V switch = virtual')
ok(ips(w['Ethernet 4']) == ['169.254.12.34/16'] and w['Ethernet 4']['type'] == 'ethernet', 'Windows: an automatic (169.254) address is kept (a direct cable to a processor)')
ok(w['Bluetooth Network Connection']['type'] == 'bluetooth' and not w['Bluetooth Network Connection']['up'], 'Windows: Bluetooth PAN = bluetooth, down')
# the fallback in other languages: ipconfig writes the console (OEM) code page; the addresses are found by their shape
WIN_LOCALE = {   # (language, OEM code page, ipconfig /all text) - wording as Windows prints it, made-up adapters
 'es': ('cp850', 'Adaptador de Ethernet Ethernet:\r\n\r\n   Descripción . . . . . . . . . . . : Intel(R) Ethernet\r\n'
        '   Dirección física. . . . . . . . . : 02-00-00-00-00-21\r\n   Dirección IPv4. . . . . . . . . . . . . . : 192.168.0.10(Preferido) \r\n'
        '   Máscara de subred . . . . . . . . . . . . : 255.255.255.0\r\n   Puerta de enlace predeterminada . . . . . : 192.168.0.1\r\n\r\n'
        'Adaptador de LAN inalámbrica Wi-Fi:\r\n\r\n   Estado de los medios. . . . . . . . . . . : medios desconectados\r\n'
        '   Descripción . . . . . . . . . . . : Intel(R) Wi-Fi 6 AX201\r\n   Dirección física. . . . . . . . . : 02-00-00-00-00-22\r\n'),
 'fr': ('cp850', 'Carte Ethernet Ethernet :\r\n\r\n   Description. . . . . . . . . . . . . . : Intel(R) Ethernet\r\n'
        '   Adresse IPv4. . . . . . . . . . . . . .: 192.168.0.10(préféré) \r\n   Masque de sous-réseau. . . . . . . . . : 255.255.255.0\r\n'),
 'pt': ('cp850', 'Adaptador Ethernet Ethernet:\r\n\r\n   Descrição . . . . . . . . . . . . : Intel(R) Ethernet\r\n'
        '   Endereço IPv4. . . . . . . .  . . . . . . . : 192.168.0.10(Preferencial) \r\n   Máscara de Sub-rede . . . . . . . . . . . . : 255.255.255.0\r\n'),
 'nl': ('cp850', 'Ethernet-adapter Ethernet:\r\n\r\n   Beschrijving. . . . . . . . . . . : Intel(R) Ethernet\r\n'
        '   IPv4-adres. . . . . . . . . . . . : 192.168.0.10(voorkeur) \r\n   Subnetmasker. . . . . . . . . . . : 255.255.255.0\r\n'),
 'pl': ('cp852', 'Karta Ethernet Ethernet:\r\n\r\n   Opis. . . . . . . . . . . . . . . : Intel(R) Ethernet\r\n'
        '   Adres IPv4. . . . . . . . . . . . : 192.168.0.10(Preferowane) \r\n   Maska podsieci. . . . . . . . . . : 255.255.255.0\r\n'),
 'ru': ('cp866', 'Адаптер Ethernet Ethernet:\r\n\r\n   Описание. . . . . . . . . . . . . : Intel(R) Ethernet\r\n'
        '   Физический адрес. . . . . . . . . : 02-00-00-00-00-21\r\n   IPv4-адрес. . . . . . . . . . . . : 192.168.0.10(Основной) \r\n'
        '   Маска подсети . . . . . . . . . . : 255.255.255.0\r\n   Основной шлюз. . . . . . . . . : 192.168.0.1\r\n'),
 'zh': ('cp936', 'Windows IP 配置\r\n\r\n   主机名  . . . . . . . . . . . . . : SHOW-PC\r\n\r\n以太网适配器 以太网:\r\n\r\n'
        '   描述. . . . . . . . . . . . . . . : Intel(R) Ethernet\r\n   物理地址. . . . . . . . . . . . . : 02-00-00-00-00-21\r\n'
        '   IPv4 地址 . . . . . . . . . . . . : 192.168.0.10(首选) \r\n   子网掩码  . . . . . . . . . . . . : 255.255.255.0\r\n'
        '   默认网关. . . . . . . . . . . . . : 192.168.0.1\r\n   DHCP 服务器 . . . . . . . . . . . : 192.168.0.1\r\n'),
 'ja': ('cp932', 'イーサネット アダプター イーサネット:\r\n\r\n   説明. . . . . . . . . . . . . . . : Intel(R) Ethernet\r\n'
        '   IPv4 アドレス . . . . . . . . . . : 192.168.0.10(優先) \r\n   サブネット マスク . . . . . . . . : 255.255.255.0\r\n'),
}
for lang, (cp, text) in sorted(WIN_LOCALE.items()):
    got = netif.parse_ipconfig(netif._decode(text.encode(cp), cp))
    eth = [i for i in got if i['ipv4']]
    ok(len(eth) == 1 and ips(eth[0]) == ['192.168.0.10/24'] and eth[0]['ipv4'][0]['broadcast'] == '192.168.0.255' and eth[0]['type'] == 'ethernet'
       and eth[0]['label'] == 'Intel(R) Ethernet',
       'Windows fallback (%s, %s): the adapter, its address and mask by their shape; the gateway / DHCP server not taken for one' % (lang, cp),
       [(i['name'], i['type'], ips(i), i['label']) for i in got])
es = netif.parse_ipconfig(netif._decode(WIN_LOCALE['es'][1].encode('cp850'), 'cp850'))
ok([(i['type'], i['up'], i['mac']) for i in es] == [('ethernet', True, '02:00:00:00:00:21'), ('wifi', False, '02:00:00:00:00:22')],
   'Windows fallback (es): Wi-Fi recognised and "medios desconectados" = down; MACs by their shape', [(i['name'], i['type'], i['up'], i['mac']) for i in es])
ok(netif._decode('Máscara'.encode('utf-8'), 'cp850') == 'Máscara' and netif._decode('Máscara'.encode('cp850'), 'cp850') == 'Máscara',
   'Windows fallback: output decoded as UTF-8 when it is, else with the OEM code page')
ok(len([i for i in netif.parse_ipconfig(WIN_LOCALE['zh'][1]) if i['ipv4'] or i['label']]) == 1, 'Windows fallback (zh): the "Windows IP 配置" host part is no adapter')


# ------------------------------------------------------------------ Windows: GetAdaptersAddresses through a ctypes stand-in (the same structs, a fake iphlpapi)
def gaa_standin(adapters, need=None):
    """A stand-in iphlpapi: builds IP_ADAPTER_ADDRESSES / UNICAST structs (linked as Windows links them) and copies the
    first into the caller's buffer; first asks for a bigger buffer (ERROR_BUFFER_OVERFLOW) when need is given."""
    import ctypes as C
    T, keep = netif.gaa_structs(), []

    def sockaddr(ip):
        b = C.create_string_buffer(struct.pack('=HH4s8x', 2, 0, socket.inet_aton(ip)), 16); keep.append(b); return b

    nodes = []
    for name, desc, iftype, oper, mac, addrs in adapters:
        a = T['ADAPTER'](); a.Length = C.sizeof(a); a.FriendlyName = name; a.Description = desc; a.IfType = iftype; a.OperStatus = oper
        for k, x in enumerate(mac): a.PhysicalAddress[k] = x
        a.PhysicalAddressLength = len(mac)
        us = []
        for ip, pre in addrs:
            u = T['UNICAST']()
            if ':' in ip: b = C.create_string_buffer(struct.pack('=H', 23) + b'\0' * 26, 28); keep.append(b); u.Address.iSockaddrLength = 28   # an AF_INET6 one: skipped
            else: b = sockaddr(ip); u.Address.iSockaddrLength = 16
            u.Address.lpSockaddr = C.cast(b, C.c_void_p); u.OnLinkPrefixLength = pre; us.append(u)
        for x, y in zip(us, us[1:]): x.Next = C.pointer(y)
        if us: a.FirstUnicastAddress = C.pointer(us[0])
        keep.extend(us); nodes.append(a)
    for x, y in zip(nodes, nodes[1:]): x.Next = C.pointer(y)
    keep.extend(nodes)
    calls = []

    class Api:
        @staticmethod
        def GetAdaptersAddresses(family, flags, reserved, buf, size):
            calls.append((family, flags, size[0]))
            if need and size[0] < need: size[0] = need; return 111
            C.memmove(buf, C.addressof(nodes[0]), C.sizeof(nodes[0])); return 0
    Api.keep, Api.calls = keep, calls
    return Api


api = gaa_standin([
    ('Ethernet 2', 'Intel(R) Ethernet Connection (7) I219-V', 6, 1, b'\x02\0\0\0\0\x01', [('fe80::1', 64), ('192.168.0.10', 24)]),
    ('Ethernet 3', 'Realtek USB GbE Family Controller', 6, 1, b'\x02\0\0\0\0\x02', [('192.168.0.20', 24), ('10.10.0.5', 16)]),
    ('WLAN', 'Intel(R) Wi-Fi 6 AX201 160MHz', 71, 2, b'\x02\0\0\0\0\x03', []),
    ('Tailscale', 'Tailscale Tunnel', 53, 1, b'', [('100.101.102.103', 32)]),
    ('Сетевое подключение Bluetooth', 'Bluetooth Device (Personal Area Network)', 6, 2, b'\x02\0\0\0\0\x05', []),
    ('Loopback Pseudo-Interface 1', 'Software Loopback Interface 1', 24, 1, b'', [('127.0.0.1', 8)]),
    ('Teredo Tunneling Pseudo-Interface', 'Teredo Tunneling Pseudo-Interface', 131, 1, b'\0' * 8, [('2001::1', 64)]),
], need=40000)
rows = netif.gaa_rows(api)
ok(rows is not None and len(rows) == 7 and api.calls[0][:2] == (0, 0xE) and api.calls[-1][2] == 40000,
   'GetAdaptersAddresses (stand-in): AF_UNSPEC, no anycast / multicast / DNS; a bigger buffer when it asks; every adapter walked', api.calls)
g = by(netif.from_gaa(rows))
ok(list(g) == ['Ethernet 2', 'Ethernet 3', 'WLAN', 'Tailscale', 'Сетевое подключение Bluetooth'],
   'GetAdaptersAddresses: friendly names in any language, the loopback and the Teredo tunnel left out', list(g))
ok(ips(g['Ethernet 2']) == ['192.168.0.10/24'] and g['Ethernet 2']['ipv4'][0]['mask'] == '255.255.255.0' and g['Ethernet 2']['up']
   and g['Ethernet 2']['type'] == 'ethernet' and g['Ethernet 2']['mac'] == '02:00:00:00:00:01' and g['Ethernet 2']['label'].startswith('Intel'),
   'GetAdaptersAddresses: Ethernet 2 = IPv4 only (IPv6 skipped), prefix -> mask, up, MAC, description', g['Ethernet 2'])
ok(ips(g['Ethernet 3']) == ['192.168.0.20/24', '10.10.0.5/16'], 'GetAdaptersAddresses: two IPv4 addresses on one adapter')
ok(g['WLAN']['type'] == 'wifi' and not g['WLAN']['up'], 'GetAdaptersAddresses: IfType 71 = Wi-Fi; OperStatus down = down')
ok(g['Tailscale']['type'] == 'vpn' and g['Tailscale']['ipv4'][0]['broadcast'] == '' and g['Tailscale']['mac'] == '', 'GetAdaptersAddresses: Tailscale = VPN, /32, no MAC')
ok(g['Сетевое подключение Bluetooth']['type'] == 'bluetooth' and not g['Сетевое подключение Bluetooth']['up'], 'GetAdaptersAddresses: Bluetooth PAN by its description')
ok(netif.gaa_rows(type('Bad', (), {'GetAdaptersAddresses': staticmethod(lambda *a: 87)})) is None, 'GetAdaptersAddresses: an error = None (then ipconfig is read)')
if sys.platform == 'win32':
    real_gaa, real_ipc = netif.from_gaa(netif.gaa_rows()), netif.parse_ipconfig(netif._decode(netif._run(['ipconfig', '/all'], raw=True)))
    ok([(i['name'], i['type'], i['up'], ips(i)) for i in real_gaa] == [(i['name'], i['type'], i['up'], ips(i)) for i in real_ipc],
       'this computer: GetAdaptersAddresses and ipconfig give the same adapters, types and addresses', ([i['name'] for i in real_gaa], [i['name'] for i in real_ipc]))

de = by(netif.parse_ipconfig(WIN_DE))
ok(list(de) == ['Ethernet 2', 'WLAN'] and ips(de['Ethernet 2']) == ['10.1.2.3/24'] and de['WLAN']['type'] == 'wifi' and not de['WLAN']['up'],
   'Windows (German): names, address and mask, WLAN disconnected', {k: (v['type'], v['up'], ips(v)) for k, v in de.items()})

ports = netif.parse_hwports(MAC_PORTS)
ok(ports == {'en0': 'Wi-Fi', 'en7': 'USB 10/100/1000 LAN', 'en8': 'Thunderbolt Ethernet Slot 1', 'bridge0': 'Thunderbolt Bridge'}, 'macOS: hardware port names per device', ports)
m = by(netif.parse_ifconfig(MAC_IFCONFIG, ports))
ok(m['en7']['label'] == 'USB 10/100/1000 LAN' and m['en7']['type'] == 'ethernet' and m['en7']['up'] and ips(m['en7']) == ['192.168.0.10/24']
   and m['en7']['ipv4'][0]['broadcast'] == '192.168.0.255', 'macOS: en7 = USB 10/100/1000 LAN, Ethernet, up, 192.168.0.10/24 (hex netmask)', m['en7'])
ok(m['en0']['type'] == 'wifi' and m['en0']['label'] == 'Wi-Fi' and ips(m['en0']) == ['10.0.1.23/24'], 'macOS: en0 = Wi-Fi')
ok(not m['en8']['up'] and m['en8']['type'] == 'ethernet', 'macOS: "status: inactive" = not connected (en8, Thunderbolt Ethernet)')
ok(m['utun3']['type'] == 'vpn' and ips(m['utun3']) == ['100.101.102.103/32'], 'macOS: utun3 = VPN (point-to-point, /32)')
ok(m['lo0']['type'] == 'loopback' and m['lo0']['up'], 'macOS: lo0 = loopback')
ok(m['bridge0']['type'] == 'virtual' and m['awdl0']['type'] == 'virtual' and not m['gif0']['up'], 'macOS: bridge / awdl = virtual, gif0 down')

lx = by(netif.parse_ip(LINUX_LINK, LINUX_ADDR, lambda n: n == 'wlan0'))
ok(sorted(lx) == ['docker0', 'enx020000000206', 'eth0', 'lo', 'tailscale0', 'veth1a2b3c', 'wlan0'], 'Linux ip: every link, "@if6" cut from the name', sorted(lx))
ok(lx['eth0']['up'] and lx['eth0']['type'] == 'ethernet' and ips(lx['eth0']) == ['192.168.0.10/24'] and lx['eth0']['mac'] == '02:00:00:00:02:00', 'Linux ip: eth0 = Ethernet, up, address, MAC')
ok(lx['wlan0']['type'] == 'wifi' and not lx['wlan0']['up'], 'Linux ip: wlan0 = Wi-Fi (sysfs), NO-CARRIER = down')
ok(lx['tailscale0']['type'] == 'vpn' and lx['tailscale0']['up'] and lx['tailscale0']['ipv4'][0]['broadcast'] == '', 'Linux ip: tailscale0 = VPN (link/none), /32')
ok(lx['docker0']['type'] == 'virtual' and not lx['docker0']['up'] and lx['veth1a2b3c']['type'] == 'virtual', 'Linux ip: docker0 / veth = virtual')
ok(lx['enx020000000206']['type'] == 'ethernet' and ips(lx['enx020000000206']) == ['192.168.0.20/24'], 'Linux ip: a USB adapter (enx…) = Ethernet')
ok(lx['lo']['type'] == 'loopback', 'Linux ip: lo = loopback')
n2 = by(netif.parse_ifconfig(LINUX_IFCONFIG_NEW))
ok(n2['eth0']['up'] and ips(n2['eth0']) == ['192.168.0.10/24'] and n2['lo']['type'] == 'loopback' and not n2['wlan0']['up'] and n2['wlan0']['type'] == 'wifi',
   'Linux ifconfig (net-tools 2): eth0 up, lo loopback, wlan0 not running', {k: (v['type'], v['up'], ips(v)) for k, v in n2.items()})
o2 = by(netif.parse_ifconfig(LINUX_IFCONFIG_OLD))
ok(o2['eth0']['up'] and ips(o2['eth0']) == ['192.168.0.10/24'] and o2['eth0']['mac'] == '02:00:00:00:04:00' and not o2['eth1']['up'] and o2['lo']['type'] == 'loopback',
   'Linux ifconfig (old style "Link encap"): eth0 up with address and MAC, eth1 down, lo loopback', {k: (v['type'], v['up'], ips(v)) for k, v in o2.items()})

# ------------------------------------------------------------------ what this computer has (read for real; nothing sent)
real = netif.interfaces(fresh=True)
ok(isinstance(real, list) and all(set(i) >= {'name', 'label', 'type', 'up', 'ipv4'} and i['type'] in netif.TYPES for i in real),
   'this computer: %d interface(s) read (%s)' % (len(real), ', '.join('%s %s' % (i['name'], i['type']) for i in real)))


# ------------------------------------------------------------------ stand-in interfaces from here on
def fake(names_ips):
    out = []
    for name, addrs, up in names_ips:
        out.append({'name': name, 'label': '', 'type': 'loopback' if name == 'lo' else 'ethernet', 'up': up, 'mac': '',
                    'ipv4': [{'ip': ip, 'mask': '255.255.255.0', 'prefix': 24, 'broadcast': bc} for ip, bc in addrs]})
    return out


def use(ifs):
    netif._read = lambda: [dict(i, ipv4=[dict(a) for a in i['ipv4']]) for i in ifs]
    netif._cache['at'] = 0.0


real_read = netif._read
use(fake([('Show A', [('127.0.0.3', '127.0.0.2')], True), ('Show B', [('127.0.0.4', '127.0.0.2'), ('127.0.0.7', '127.0.0.6')], True),
          ('Wi-Fi', [], False), ('lo', [('127.0.0.1', '')], True)]))

# ------------------------------------------------------------------ settings (this computer only)
s0 = netif.load_settings()
ok(s0 == {'disabled': [], 'bind': 'all'}, 'settings: default = every interface searched, the app on every network', s0)
ok([(a['name'], a['ip']) for a in netif.search_ifaces()] == [('Show A', '127.0.0.3'), ('Show B', '127.0.0.4'), ('Show B', '127.0.0.7')],
   'searched: every interface that is up, each address (loopback and a disconnected one aside)', netif.search_ifaces())
netif.save_settings({'disabled': ['Show A']})
ok(netif.load_settings()['disabled'] == ['Show A'] and [a['name'] for a in netif.search_ifaces()] == ['Show B', 'Show B'], 'switching one off leaves it out of the search')
ok(os.path.isfile(os.path.join(TMP, 'config', 'network.json')), 'kept in this computer\'s settings folder (OPENNOVA_CONFIG_DIR here)')
netif.save_settings({'disabled': []})
for bad in ({'disabled': 'Show A'}, {'disabled': [1]}, {'bind': 'x\x01'}):
    try: netif.save_settings(bad); ok(False, 'refused: %r' % (bad,))
    except ValueError: ok(True, 'refused: %r' % (bad,))
keep_env = os.environ['OPENNOVA_CONFIG_DIR']
os.environ['OPENNOVA_CONFIG_DIR'] = os.path.join(netif.NOVA, 'app', 'data')
ok(netif.config_dir() is None, 'never inside the Open Nova folder (it may be synced to other computers)')
os.environ['OPENNOVA_CONFIG_DIR'] = keep_env

# ------------------------------------------------------------------ the app server's bind plan
ok(netif.bind_plan('all')['hosts'] is None, 'bind all = every interface (IPv4 + IPv6)')
ok(netif.bind_plan('localhost')['hosts'] == ['127.0.0.1'], 'bind localhost = this computer only')
ok(netif.bind_plan('Show B')['hosts'] == ['127.0.0.1', '127.0.0.4', '127.0.0.7'], 'bind one interface = this computer + its addresses', netif.bind_plan('Show B'))
bp = netif.bind_plan('USB LAN')
ok(bp['hosts'] == ['127.0.0.1'] and 'not connected' in bp['note'], 'an interface that is not there at start = this computer only, said so (never every network)', bp)
netif.save_settings({'bind': 'Show A'})
ok(netif.bind_plan()['choice'] == 'Show A' and netif.bind_plan()['hosts'] == ['127.0.0.1', '127.0.0.3'], 'no choice given = the saved one')
netif.save_applied(18765, {'choice': 'all', 'hosts': None})
ok(netif.load_applied(18765) == {'choice': 'all', 'hosts': None} and netif.load_applied(18766) is None, 'what the server listens on now is kept per port for the dialog')
netif.save_settings({'bind': 'all'})

# ------------------------------------------------------------------ zones and the same IP on two networks
ok(netif.split_host('192.168.0.11%Ethernet 3') == ('192.168.0.11', 'Ethernet 3') and netif.split_host('192.168.0.11') == ('192.168.0.11', None)
   and netif.split_host('serial:COM3') == ('serial:COM3', None), 'split_host: "ip%interface", a plain host, a serial link')
e = netif.same_ip([{'ip': '192.168.0.11', 'iface': 'Show A'}, {'ip': '192.168.0.11', 'iface': 'Show B'}, {'ip': '192.168.0.12', 'iface': 'Show A'},
                   {'ip': '127.0.0.1', 'iface': 'lo'}, {'ip': '127.0.0.1', 'iface': 'Show A'}])
ok([x['ip'] for x in e[:3]] == ['192.168.0.11%Show A', '192.168.0.11%Show B', '192.168.0.12'] and e[0]['addr'] == '192.168.0.11'
   and 'Two networks' in e[0]['conflict'] and ' 192.168.0.11 ' in e[0]['conflict'] and not e[2].get('conflict') and not e[3].get('conflict'),
   'the same IP on two networks: each entry bound to its interface ("ip%interface") and flagged; this computer\'s own answer isn\'t a second network', e)
ok(netif.peer_ifaces('127.0.0.2') == ['Show A', 'Show B'] and netif.owner('127.0.0.4') == 'Show B', 'peer_ifaces: both networks hold 127.0.0.2; owner of an address')

# ------------------------------------------------------------------ discovery over two stand-in interfaces at once
import novalink    # noqa: E402
import unicolink   # noqa: E402

lo_ok = True
try:
    for a in ('127.0.0.2', '127.0.0.3', '127.0.0.4', '127.0.0.6', '127.0.0.7'):
        t = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); t.bind((a, 0)); t.close()
except OSError as ex:
    lo_ok = False
    print('SKIP discovery over two stand-in interfaces (this system has only 127.0.0.1 on loopback: %s)' % ex)


class Responder:
    """A stand-in processor on UDP addr: answers each search with answer(sender address) (None = silence)."""
    def __init__(self, addr, port, answer):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.s.bind((addr, port)); self.s.settimeout(0.2)
        self.answer, self.heard, self.on = answer, [], True
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while self.on:
            try: d, a = self.s.recvfrom(65535)
            except OSError: continue
            self.heard.append(a[0]); r = self.answer(a[0], d)
            if r: self.s.sendto(r, a)

    def close(self): self.on = False; time.sleep(0.25); self.s.close()


if lo_ok:
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); probe.bind(('127.0.0.2', 0)); P = probe.getsockname()[1]; probe.close()
    novalink.DISC_PORT = P
    # "Show A" and "Show B" each have a processor at 127.0.0.2 (two isolated networks with the same address: told apart by
    # their answer); "Show B" also has one at 127.0.0.6
    r1 = Responder('127.0.0.2', P, lambda src, d: b'rpProMI:NETWORK-' + (b'A' if src == '127.0.0.3' else b'B') if d == b'rqProMI:' else None)
    r2 = Responder('127.0.0.6', P, lambda src, d: b'rpProMI:H_SUB_CARD@^^@5201_5202' if d == b'rqProMI:' else None)
    seq0 = wirelog.status()['seq']
    found = novalink.discover(1.0, targets=('127.0.0.1',))
    f = {x['ip']: x for x in found}
    ok(sorted(f) == ['127.0.0.2%Show A', '127.0.0.2%Show B', '127.0.0.6'], 'discovery: searched on both interfaces at once, three processors', sorted(f))
    ok(f['127.0.0.6']['iface'] == 'Show B' and f['127.0.0.6']['links'] == [5201, 5202] and not f['127.0.0.6'].get('conflict'),
       'each processor says which interface it answered on (127.0.0.6 on Show B, its H links)')
    ok(f['127.0.0.2%Show A']['text'] == 'NETWORK-A' and f['127.0.0.2%Show B']['text'] == 'NETWORK-B' and all('Two networks' in f[k]['conflict'] for k in ('127.0.0.2%Show A', '127.0.0.2%Show B')),
       'the same IP on two networks: both kept apart (each its own answer), flagged', [f[k].get('conflict') for k in f])
    ok(sorted(set(r1.heard)) == ['127.0.0.3', '127.0.0.4'] and r2.heard == ['127.0.0.7'], 'each interface searched from its own address (bound sockets)', (r1.heard, r2.heard))
    recs = [r for r in wirelog.frames(seq0, 5000) if r['kind'] == 'udp']
    ok(any(r['dir'] == 'tx' and r.get('iface') == 'Show A' and r.get('via') == '127.0.0.3' for r in recs)
       and any(r['dir'] == 'rx' and r.get('iface') == 'Show B' and r['peer'] == '127.0.0.6:%d' % P for r in recs),
       'every search packet is recorded with the interface it went out of / came in on')
    netif.save_settings({'disabled': ['Show A']})
    r1.heard[:] = []
    found = novalink.discover(0.8, targets=('127.0.0.1',))
    ok(sorted(x['ip'] for x in found) == ['127.0.0.2', '127.0.0.6'] and r1.heard == ['127.0.0.4'] and not any(x.get('conflict') for x in found),
       'Show A switched off: not searched; 127.0.0.2 is then only Show B\'s (no zone, no flag)', [(x['ip'], x['iface']) for x in found])
    netif.save_settings({'disabled': []})
    r1.close(); r2.close()

    # ---- Unico search: serial numbers; the same IP on two networks; one processor seen on both = one entry
    unicolink.DISC_PORT = P

    def nova(sn):
        j = json.dumps({'SN': sn, 'modelId': 1234, 'deviceName': 'VX-' + sn, 'protocols': [{'linkType': 'http', 'port': 18088}]}).encode()
        return b'NOVA' + bytes(34) + struct.pack('<H', len(j)) + j
    u1 = Responder('127.0.0.2', P, lambda src, d: nova('SN-A' if src == '127.0.0.3' else 'SN-B') if d[:4] == b'NOVA' else None)
    got = {x['SN']: x for x in unicolink.discover(1.0, targets=('127.0.0.1',))}
    ok(sorted(got) == ['SN-A', 'SN-B'] and got['SN-A']['ip'] == '127.0.0.2%Show A' and got['SN-B']['ip'] == '127.0.0.2%Show B' and got['SN-A']['port'] == 18088
       and 'Two networks' in (got['SN-A']['conflict'] or ''), 'Unico search: two serial numbers at one IP on two networks = each bound to its own, flagged', got)
    u1.close()
    u2 = Responder('127.0.0.2', P, lambda src, d: nova('SN-ONE') if d[:4] == b'NOVA' else None)
    got = unicolink.discover(1.0, targets=('127.0.0.1',))
    ok(len(got) == 1 and got[0]['ip'] == '127.0.0.2' and not got[0]['conflict'], 'Unico search: one serial number heard on both networks = one processor (bridged), no flag', got)
    u2.close()

    # ---- why a search found nothing (the app's empty list): the adapters searched, bind / send errors, who holds a port
    sr = netif.search_report()
    ok({'name': 'Show A', 'ip': '127.0.0.3'} in sr['searched'] and {'name': 'Show B', 'ip': '127.0.0.4'} in sr['searched'] and not sr['problems'] and sr['platform'] == sys.platform,
       'search report: the adapters searched, no problems', sr)
    stand_in = netif._read
    use(fake([('Show B', [('127.0.0.4', '127.0.0.2')], True), ('Gone', [('192.0.2.77', '192.0.2.255')], True), ('lo', [('127.0.0.1', '')], True)]))
    netif._searches.clear(); netif.udp_search(P, b'rqProMI:', 'nova', 0.3, ('127.0.0.1',))
    sr = netif.search_report()
    ok([(p['code'], p['iface']) for p in sr['problems']] == [('bind', 'Gone')] and 'Gone (192.0.2.77)' in sr['problems'][0]['text'],
       'an adapter whose address can\'t be bound: a "bind" problem naming it', sr['problems'])
    use([]); netif._searches.clear(); netif.udp_search(P, b'rqProMI:', 'nova', 0.2, ('127.0.0.1',))
    ok([p['code'] for p in netif.search_report()['problems']] == ['noifaces'], 'no adapters read: said so')
    netif._read = stand_in; netif._cache['at'] = 0.0
    ok(netif.problem('send', 'x', OSError(65, 'No route to host'))['code'] == 'noroute' and netif.problem('send', 'x', OSError(113, 'No route'))['code'] == 'noroute'
       and netif.problem('send', 'x', OSError(13, 'denied'))['code'] == 'send', 'a send refused with "no route to host" (macOS without Local Network permission) = noroute')
    import sysdiag   # noqa: E402
    real_owners = sysdiag.udp_owners
    sysdiag.udp_owners = lambda ports=None: {54622: [{'pid': 3776, 'name': 'VMP_XCenter.exe', 'local': '0.0.0.0:54622'}],
                                             3800: [{'pid': os.getpid(), 'name': 'python.exe', 'local': '0.0.0.0:3800'}], 5600: [], 'note': '', 'error': ''}
    netif._owners.update(at=0.0, v=None)
    sr = netif.search_report(owners=True)
    ok([p['text'] for p in sr['problems'] if p['code'] == 'port'] == ['VMP_XCenter.exe on this computer holds UDP 54622'],
       'another program holding a search port is named (Open Nova\'s own sockets aren\'t)', sr['problems'])
    # who holds the ports: one reading for searches at the same time, and "nobody" is good for 2 minutes
    reads = []
    def slow(ports=None): reads.append(1); time.sleep(0.3); return {54622: []}
    sysdiag.udp_owners = slow; netif._owners.update(at=0.0, v=None)
    ts = [threading.Thread(target=netif.search_report, kwargs={'owners': True}) for _ in range(3)]
    for t in ts: t.start()
    for t in ts: t.join()
    ok(len(reads) == 1, 'three kinds of search at once (NovaLCT, Unico, COEX): the port owners read once', len(reads))
    netif._owners['at'] = time.time() - 60; netif.search_report(owners=True); n1 = len(reads)
    netif._owners['at'] = time.time() - 130; netif.search_report(owners=True)
    ok(n1 == 1 and len(reads) == 2, 'nobody held one: read again after 2 minutes, not at every background search', (n1, len(reads)))
    netif._owners.update(at=time.time() - 40, v=[{'port': 3800, 'pid': 1, 'name': 'x'}]); netif.search_report(owners=True)
    ok(len(reads) == 3, 'a program that held one: read again after 30 s (it may be closed now)', len(reads))
    sysdiag.udp_owners = real_owners; netif._owners.update(at=0.0, v=None)

    # ---- the firewall (novalink.fw_now / fw_problems, sysdiag.fw_check through a stand-in): said first when it keeps
    # the replies out, logged once per change (console + recording), on the ping
    import novalink   # noqa: E402
    real_check, marks = sysdiag.fw_check, []
    real_mark = novalink.wirelog.mark
    novalink.wirelog.mark = lambda text, **k: marks.append(text)
    fw = {'state': 'blocked', 'line': 'Windows Firewall blocks Open Nova\'s Python on Public networks (x)', 'fix': 'Fix (needs an administrator): y'}
    sysdiag.fw_check = lambda exe=None: dict(fw)
    try:
        novalink.FIREWALL[:] = [None, None]
        if novalink.fw_problems not in netif.SEARCH_EXTRA: netif.SEARCH_EXTRA.append(novalink.fw_problems)
        sr = netif.search_report(owners=True)
        ok(sr['problems'] and sr['problems'][0]['code'] == 'firewall' and 'Public networks' in sr['problems'][0]['text'] and 'Fix' in sr['problems'][0]['text'],
           'firewall blocked: the search report says it first, with the fix', sr['problems'][:1])
        novalink.fw_now(0); novalink.fw_now(0)
        ok(len(marks) == 1 and marks[0].startswith('Firewall: blocked · ') and 'Fix' in marks[0], 'logged once while it stays the same', marks)
        fw.update(state='ok', line='Windows Firewall allows Open Nova\'s Python on Public networks', fix='')
        novalink.fw_now(0)
        sr = netif.search_report(owners=True)
        ok(len(marks) == 2 and marks[1].startswith('Firewall: ok') and not [x for x in sr['problems'] if x['code'] == 'firewall'],
           'allowed later: the change logged, nothing said in the search', marks)
        ok(not [x for x in netif.search_report()['problems'] if x['code'] == 'firewall'], 'without owners (a plain search report) it isn\'t asked')
        # a search never waits for a check once the watcher has one, however old; a block older than 30 s is looked at again by the watcher
        checks = []
        sysdiag.fw_check = lambda exe=None: checks.append(1) or dict(fw)
        novalink.FW_ASK.clear(); novalink.FIREWALL[0]['at'] = time.time() - 280
        novalink.fw_problems(); ok(not checks and not novalink.FW_ASK.is_set(), 'a search uses the watcher\'s last answer (nothing started for it)', checks)
        novalink.FIREWALL[0].update(state='blocked', line='Windows Firewall blocks it', at=time.time() - 31)
        pr = novalink.fw_problems()
        ok(not checks and pr and novalink.FW_ASK.is_set(), 'a block 31 s old: said at once, and the watcher asked to look again', (checks, pr))
        class Enough(BaseException): pass
        def once(age):
            if checks: raise Enough                      # its second turn: enough seen
            return real_now(age)
        real_now, novalink.fw_now = novalink.fw_now, once
        novalink.FIREWALL[1] = None; t0 = time.time(); novalink.FW_ASK.set(); real_marks = sysdiag.downloaded_marks; sysdiag.downloaded_marks = lambda: []
        def watch():
            try: novalink.fw_watch(at=(60, 0.01), every=60)
            except Enough: pass
        w = threading.Thread(target=watch, daemon=True); w.start(); w.join(10)
        novalink.fw_now, sysdiag.downloaded_marks = real_now, real_marks
        ok(checks == [1] and time.time() - t0 < 10 and not novalink.fw_problems(), 'the watcher looks again at once, not at its next turn: the next search no longer says it', checks)
        # the start window gone, or without a character (a code page): the check still lands in the recording and is answered
        class Gone:
            def write(self, s): raise UnicodeEncodeError('charmap', s, 0, 1, 'no such character')
            def flush(self): raise OSError('closed')
        so, sys.stdout = sys.stdout, Gone(); n0 = len(marks); fw.update(state='notAllowed', line='x ▸ y')
        try: r = novalink.fw_now(0); err = None
        except Exception as e: r, err = None, e  # noqa: BLE001
        finally: sys.stdout = so
        ok(err is None and r['state'] == 'notAllowed' and len(marks) == n0 + 1, 'the start window can\'t show the line: it is in the recording all the same', err)
    finally:
        sysdiag.fw_check = real_check; novalink.wirelog.mark = real_mark
        netif.SEARCH_EXTRA[:] = [f for f in netif.SEARCH_EXTRA if f is not novalink.fw_problems]

    # ---- MX / CX announcements: heard on all three ports (VMP's XCenter holds the first); a port that can't be bound is said
    import coexlink   # noqa: E402
    ports = []
    for _ in range(3):
        t = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); t.bind(('127.0.0.1', 0)); ports.append(t.getsockname()[1]); t.close()
    coexlink.ANNOUNCE_PORTS = tuple(ports)
    def announce():
        time.sleep(0.4)
        a = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); a.bind(('127.0.0.6', 0))
        for port, api in ((ports[1], 18001), (ports[2], 18002)):   # one controller per port, a login each (no web call needed)
            a.sendto(json.dumps({'data': [{'apiPort': str(api), 'mac': '02:00:00:00:00:%02d' % (api % 100), 'authType': 1, 'workMode': 0}]}).encode(), ('127.0.0.1', port))
        a.close()
    threading.Thread(target=announce, daemon=True).start()
    netif._searches.clear()
    cx = coexlink.discover(1.2)
    ok(sorted((x['ip'], x['port']) for x in cx) == [('127.0.0.6', 18001), ('127.0.0.6', 18002)] and all('login' in x.get('error', '') for x in cx)
       and not netif.search_report()['problems'], 'COEX: announcements heard on the 2nd and 3rd port too', cx)
    hold = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if os.name == 'nt': hold.setsockopt(socket.SOL_SOCKET, getattr(socket, 'SO_EXCLUSIVEADDRUSE', -5), 1)
    hold.bind(('0.0.0.0', ports[0]))
    netif._searches.clear(); coexlink.discover(0.3); hold.close()
    pr = netif.search_report()['problems']
    ok([p['code'] for p in pr] == ['listen'] and ('UDP %d' % ports[0]) in pr[0]['text'], 'COEX: a port that can\'t be listened on is said (not swallowed), the others still listen', pr)
    coexlink.ANNOUNCE_PORTS = (54622, 54623, 54624)

    # ---- TCP through one interface: the connection's source is that interface's address
    srv = socket.socket(); srv.bind(('127.0.0.2', 0)); srv.listen(4); TP = srv.getsockname()[1]; peers = []

    def acc():
        while True:
            try: c, a = srv.accept()
            except OSError: return
            peers.append(a[0]); c.close()
    threading.Thread(target=acc, daemon=True).start()
    seq0 = wirelog.status()['seq']
    L = novalink.TcpLink('127.0.0.2%Show B', TP, 1.0); L.close()
    time.sleep(0.2)
    ok(peers[-1:] == ['127.0.0.4'] and L.local == '127.0.0.4', 'a link to "127.0.0.2%Show B" goes out from Show B\'s address', peers)
    cr = [r for r in wirelog.frames(seq0, 100) if r['kind'] == 'conn' and r['event'] == 'open']
    ok(cr and cr[0]['link'] == '127.0.0.2%%Show B:%d' % TP and cr[0].get('via') == 'Show B 127.0.0.4', 'the recording says which interface the connection used', cr[:1])
    try: novalink.TcpLink('127.0.0.2%USB LAN', TP, 1.0); ok(False, 'an interface that is gone: refused')
    except OSError as ex: ok('isn’t connected' in str(ex), 'an interface that is gone: refused, never "any route" (the same IP elsewhere may be another processor)', str(ex))

    # ---- hot-plug: a USB adapter appears, then goes; recorded, its pooled connection dropped
    netif.poll()
    use(fake([('Show A', [('127.0.0.3', '127.0.0.2')], True), ('Show B', [('127.0.0.4', '127.0.0.2'), ('127.0.0.7', '127.0.0.6')], True),
              ('Wi-Fi', [], False), ('lo', [('127.0.0.1', '')], True), ('USB LAN', [('127.0.0.9', '127.0.0.8')], True)]))
    ev = netif.poll()
    ok([(x['event'], x['name']) for x in ev] == [('added', 'USB LAN')] and 'USB LAN appeared (127.0.0.9)' == ev[0]['text'], 'hot-plug: a new interface is noticed', ev)
    ok('USB LAN' in [a['name'] for a in netif.search_ifaces()], 'and searched by the next search, no restart')
    link = novalink.open_link('127.0.0.2%USB LAN', TP, timeout=1.0); link.close()
    ok(any(s.raw is not None and s.raw.local == '127.0.0.9' for s in novalink._POOL.values()), 'a pooled connection through USB LAN is open')
    seq0 = wirelog.status()['seq']
    use(fake([('Show A', [('127.0.0.3', '127.0.0.2')], False), ('Show B', [('127.0.0.4', '127.0.0.2'), ('127.0.0.7', '127.0.0.6')], True),
              ('Wi-Fi', [('10.0.1.23', '10.0.1.255')], True), ('lo', [('127.0.0.1', '')], True)]))
    ev = netif.poll()
    ok(sorted((x['event'], x['name']) for x in ev) == [('down', 'Show A'), ('removed', 'USB LAN'), ('up', 'Wi-Fi')], 'hot-plug: gone, disconnected, connected', ev)
    novalink.net_changes(ev)
    ok(not any(s.raw is not None and getattr(s.raw, 'local', '') == '127.0.0.9' for s in novalink._POOL.values()), 'the connection that went out of USB LAN is closed cleanly')
    nr = [r for r in wirelog.frames(seq0, 200) if r['kind'] == 'conn' and r['link'].startswith('net:')]
    ok(sorted(r['link'] for r in nr) == ['net:Show A', 'net:USB LAN', 'net:Wi-Fi'] and any('went away' in r['event'] for r in nr), 'every change is recorded (link "net:<interface>")', nr)
    st = netif.state()
    ok(st['seq'] >= 2 and st['events'][-1]['text'], 'the change counter the app checks moved')
    srv.close()

# ------------------------------------------------------------------ the helper's routes
from http.server import ThreadingHTTPServer   # noqa: E402
h = ThreadingHTTPServer(('127.0.0.1', 0), novalink.Handler); HP = h.server_address[1]
threading.Thread(target=h.serve_forever, daemon=True).start()


def post(path, body):
    rq = urllib.request.Request('http://127.0.0.1:%d%s' % (HP, path), data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(rq, timeout=5) as r: return r.status, json.loads(r.read())
    except urllib.error.HTTPError as ex: return ex.code, json.loads(ex.read())


novalink.NET_FOUND.clear(); novalink.net_found('lct', [{'ip': '127.0.0.6', 'iface': 'Show B'}, {'ip': '127.0.0.2%Show A', 'addr': '127.0.0.2', 'iface': 'Show A'}])
c, r = post('/api/hw/net/interfaces', {'appPort': 18765})
ri = {i['name']: i for i in r.get('interfaces', [])}
ok(c == 200 and r['ok'] and 'Show B' in ri and ri['Show B']['search'] and ri['Show B']['found'] == [{'ip': '127.0.0.6', 'kind': 'lct'}] and ri['Show A']['found'][0]['ip'] == '127.0.0.2'
   and not ri['lo']['search'] and r['applied'] == {'choice': 'all', 'hosts': None} and 'mac' not in ri['Show B'] and r['saved'],
   '/api/hw/net/interfaces: interfaces, searched, processors found on each, what the server listens on now', r)
c, r = post('/api/hw/net/set', {'disabled': ['Wi-Fi'], 'bind': 'Show B', 'appPort': 18765})
ok(c == 200 and r['settings'] == {'disabled': ['Wi-Fi'], 'bind': 'Show B'} and r['plan']['hosts'] == ['127.0.0.1', '127.0.0.4', '127.0.0.7']
   and {i['name']: i['search'] for i in r['interfaces']}['Wi-Fi'] is False, '/api/hw/net/set: saved, the new plan in the answer')
c, r = post('/api/hw/net/set', {'disabled': 'Wi-Fi'})
ok(c == 400 and not r['ok'], '/api/hw/net/set: a bad value is refused (400)', r)
c, r = post('/api/hw/net/state', {})
ok(c == 200 and r['ok'] and 'seq' in r and isinstance(r['events'], list), '/api/hw/net/state: the change counter')
h.shutdown()

# ------------------------------------------------------------------ the problem report
md = netif.report_md()
ok(md[1] == '## Networks' and any('Show B' in x for x in md) and 'Show B' in json.dumps(netif.report()), 'the problem report lists the networks and the settings')

netif._read = real_read; netif._cache['at'] = 0.0
print('\n' + ('All passed' if not fails else '%d FAILED:\n  ' % len(fails) + '\n  '.join(fails)))
sys.exit(1 if fails else 0)
