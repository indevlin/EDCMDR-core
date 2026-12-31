"""What a commander shares: switches (spec shares) over the data categories, and the financial switch.

share_categories names the categories each switch covers; a category is shared when any of its switches is on.
statistics_groups puts statistics sections under the switches of their loops (combat, crime, exploration, exobiology,
mining, trade), CMDR PII (Deaths), the fleet carrier, squadron, engineering and social; every other section is under
statistics. statistics_key_groups puts single figures elsewhere: Bank_Account's ships and their upkeep under fleet,
its suits and weapons under armory, the rest (wealth, MercCoins) under statistics. statistics_omit figures (premium
stock: real-money purchases) are never sent.
share_carriers names the switch each carrier type needs. Financial adds the credit figures of shared statistics
(statistics_financial) and fleet (fleet_financial); carriers are shared whole, balances included.

strip() takes out what prefs do not share, before anything is sent; the server applies the same rules.
upgrade() reads prefs written before the switches (category keys, wealth) without sharing more than they did:
statistics becomes statistics and combat; carriers both carrier switches; cmdr only when location, ranks and
powerplay were all shared; crime and financial start off. Prefs from before the loops had switches of their own
(shares_v2) take each loop's switch and delay from statistics; social starts off.
"""
import copy
import re

from .spec import SPEC

_FIN = SPEC['statistics_financial']
_FIN_RE = re.compile(_FIN['match'], re.I)
_FIN_EXCEPT = frozenset(_FIN['except'])
_GROUP = {s: g for g, secs in SPEC['statistics_groups'].items() for s in secs}
_KEY_GROUP = {(s, k): g for s, groups in SPEC['statistics_key_groups'].items() for g, ks in groups.items() for k in ks}
OMIT = frozenset(SPEC['statistics_omit'])
_SWITCHES: dict[str, list[str]] = {}
for _f, _cats in SPEC['share_categories'].items():
    for _c in _cats:
        _SWITCHES.setdefault(_c, []).append(_f)


def legacy(p: dict) -> bool:
    return 'financial' not in p or any(f not in (p.get('share') or {}) for f in SPEC['shares_v2'])


def _v2(p: dict) -> dict:
    """The loops split out of statistics follow it."""
    share, delay = dict(p.get('share') or {}), dict(p.get('delay') or {})
    for f in SPEC['shares_v2']:
        if f not in share:
            share[f] = bool(share.get('statistics'))
            delay[f] = int(delay.get('statistics', 0) or 0)
    share.setdefault('social', False)
    delay.setdefault('social', 0)
    return dict(p, share=share, delay=delay)


def upgrade(p: dict) -> dict:
    if not legacy(p):
        return p
    if 'financial' in p:
        return _v2(p)
    share, delay = p.get('share') or {}, p.get('delay') or {}

    def on(c):
        return bool(share.get(c))

    def d(*cs):
        return max(int(delay.get(c, 0) or 0) for c in cs)

    out = {'share': {f: False for f in SPEC['shares']}, 'delay': {f: 0 for f in SPEC['shares']}}
    for c in ('armory', 'portrait', 'engineering', 'fleet', 'squadron', 'statistics', 'presence'):
        out['share'][c], out['delay'][c] = on(c), d(c)
    out['share']['combat'], out['delay']['combat'] = on('statistics'), d('statistics')
    out['share']['cmdr'] = on('location') and on('ranks') and on('powerplay')
    out['delay']['cmdr'] = d('location', 'ranks', 'powerplay')
    for f in ('fleet_carrier', 'squadron_carrier'):
        out['share'][f], out['delay'][f] = on('carriers'), d('carriers')
    out['presence'] = bool(p.get('presence')) or on('presence')
    out['share']['presence'] = out['presence']
    out['financial'] = False
    out['name_history'] = bool(p.get('name_history'))
    out['events'] = bool(p.get('events', True))
    for f in SPEC['shares_v2']:
        out['share'][f], out['delay'][f] = on('statistics'), d('statistics')
    return out


def switches(cat: str) -> list[str]:
    return _SWITCHES.get(cat, [])


def shared(prefs: dict, cat: str) -> bool:
    if cat in SPEC['always_shared']:
        return True
    return any(prefs['share'].get(f) for f in switches(cat))


def group(section: str, key: str | None = None) -> str:
    """The switch a statistics section, or one of its figures (statistics_key_groups), is under."""
    if key is not None and (section, key) in _KEY_GROUP:
        return _KEY_GROUP[(section, key)]
    return _GROUP.get(section, 'statistics')


def omit(data: dict) -> dict:
    """Statistics without the figures never sent or kept (statistics_omit)."""
    return {s: {k: v for k, v in keys.items() if f'{s}.{k}' not in OMIT} if isinstance(keys, dict) else keys
            for s, keys in data.items()}


def financial(section: str, key: str) -> bool:
    return f'{section}.{key}' not in _FIN_EXCEPT and bool(_FIN_RE.search(key))


def strip(cat: str, data: dict, prefs: dict) -> dict:
    """A category's data with what prefs do not share taken out."""
    fin = bool(prefs.get('financial'))
    if cat == 'statistics':
        out = {}
        for section, keys in data.items():
            if not isinstance(keys, dict):
                continue
            kept = {k: v for k, v in keys.items() if f'{section}.{k}' not in OMIT
                    and prefs['share'].get(group(section, k)) and (fin or not financial(section, k))}
            if kept:
                out[section] = kept
        return out
    if cat == 'fleet' and not fin:
        data = copy.deepcopy(data)
        for s in data.get('ships') or []:
            for f in SPEC['fleet_financial']:
                if f.startswith('modules.'):
                    for m in s.get('modules') or []:
                        if f[8:] in m:
                            m[f[8:]] = None
                elif f in s:
                    s[f] = None
        return data
    if cat == 'carriers':
        need = SPEC['share_carriers']
        return dict(data, carriers=[c for c in data.get('carriers') or []
                                    if prefs['share'].get(need.get(c.get('type'), ''))])
    return data
