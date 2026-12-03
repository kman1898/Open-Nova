"""panels.py - what every family's "read all panels" shares (Report a problem: user, 2026-12-03, "read all panels and
record them" for all processors). Stdlib only.

Each family's reader (coexlink.panels, unicolink.panels, the NovaLCT-protocol one) returns
  {ok, panels: [{cabinetId, port, index, card, serial, fpga, mcu, modules, flashOk, settings: {flat field: value}}],
   differ: {field: [value per panel]}, screen: {...}, raw: {read: answer | {error}}}
and tools/alpha.py report_md turns it into "## Panels on <processor>" with what differs on top.

  flat(d)          nested dict -> {'a.b': v}
  differ(panels)   the settings (and card / firmware / modules / module flash) that are not the same on every panel
  cell(s, col)     a report-table column (COLUMNS) from one panel's settings, whatever the family calls it
"""

IDENT = ('card', 'fpga', 'mcu', 'modules', 'flashOk')
# the report table's columns -> the flat setting names each family uses (first found wins)
COLUMNS = (('calibration', ('correctionSwitch',)),
           ('chroma', ('correctionEffectSwitch.chromaSwitchEnable',)),
           ('effectMode', ('effectMode',)),
           ('brightness', ('brightness', 'brightnessPct')),
           ('gamma', ('gamma.r', 'gamma')),
           ('colorTemp', ('colorTemperature',)),
           ('thermal', ('thermaCalAmount.value',)),
           ('hdrPeak', ('hdrEOTFInfo.peakLuminance',)),
           ('temp', ('temp',)),
           ('voltage', ('voltage',)),
           ('bitErrors', ('bitErrors',)))


def flat(d, pre=''):
    out = {}
    for k, v in (d or {}).items():
        if isinstance(v, dict): out.update(flat(v, pre + str(k) + '.'))
        else: out[pre + str(k)] = v
    return out


# live values that change on their own (a reading, not a setting): listed, never counted as "differs"
READINGS = ('temp', 'voltage', 'bitErrors', 'side', 'runtime', 'cableDisconnected')


def differ(panels):
    """{field: [value per panel]} for every setting, and card / firmware / modules / module flash, that isn't the same on
    all panels (readings such as temperature are left out: they always differ a little)."""
    if len(panels) < 2: return {}
    keys = sorted(set().union(*[set(p.get('settings') or {}) for p in panels]))
    out = {k: [(p.get('settings') or {}).get(k) for p in panels] for k in keys
           if not k.split('.')[0] in READINGS and len({repr((p.get('settings') or {}).get(k)) for p in panels}) > 1}
    for k in IDENT:
        if len({repr(p.get(k)) for p in panels}) > 1: out[k] = [p.get(k) for p in panels]
    return out


def cell(s, col):
    for k in dict(COLUMNS)[col]:
        if k in s: return s[k]
    return None
