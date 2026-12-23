"""Offline tests of the switch's host table (deploy/switch.py), on answers in SwOS's format.

The answers are written as SwOS's web interface reads them (its ``link.b`` and ``!dhost.b``), with the
ports the user read in the web interface on 10 Dec: capping Port23, filling-2 (stoppering-2 since 11 Dec)
Port17, stoppering Port18, filling Port19.
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import switch  # noqa: E402

NAMES = [f"Port{i}" for i in range(1, 25)] + ["SFP1", "SFP2"]
LINK = "{en:0x3ffffff,nm:[" + ",".join(f"'{n.encode().hex()}'" for n in NAMES) + "],prt:0x1a,sfp:0x02}"
DHOST = ("[{adr:'88a29e373eac',prt:0x16,vid:0x0001},{adr:'88a29e5ecf97',prt:0x10,vid:0x0001},"
         "{adr:'2ccf672824b1',prt:0x11,vid:0x0001},{adr:'2ccf67aee9e0',prt:0x12,vid:0x0001},"
         "{adr:'cc2de0624ec9',prt:0x00,vid:0x0001}]")
ANSWERS = {"/link.b": LINK, "/!dhost.b": DHOST}
MACS = {"172.20.100.152": "88:a2:9e:37:3e:ac", "172.20.100.153": "88:a2:9e:5e:cf:97",
        "172.20.100.155": "2c:cf:67:28:24:b1", "172.20.100.181": "2c:cf:67:ae:e9:e0"}


def offline(monkeypatch):
    monkeypatch.setattr(switch.Switch, "read", lambda self, path: switch.literal(ANSWERS[path]))
    monkeypatch.setattr(switch, "pi_mac", lambda user, host: MACS.get(host))
    return switch.Switch("172.20.100.1", "admin", "")


def test_a_swos_literal_reads_as_json():
    assert switch.literal("{a:0x1f,b:'50',c:[0x01,0x02]}") == {"a": 31, "b": "50", "c": [1, 2]}
    assert switch.decoded("506f72743233") == "Port23" and switch.decoded("41420000") == "AB"
    assert switch.mac("2CCF67AEE9E0") == "2c:cf:67:ae:e9:e0"


def test_hosts_name_their_ports_from_the_link_table(monkeypatch):
    hosts = offline(monkeypatch).hosts()
    assert [(h["port"], h["mac"]) for h in hosts][0] == ("Port1", "cc:2d:e0:62:4e:c9")
    assert {h["mac"]: h["port"] for h in hosts}["88:a2:9e:37:3e:ac"] == "Port23"


def test_each_module_is_found_on_the_port_the_user_read(monkeypatch):
    found = {m["module"]: m["port"] for m in switch.modules(offline(monkeypatch))}
    assert found == {"capping": "Port23", "stoppering-2": "Port17", "stoppering": "Port18", "filling": "Port19",
                     "inspection": None}                         # its Pi was not connected yet
