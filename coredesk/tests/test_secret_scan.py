"""The leaked-key scan (tools/secret_scan.py, run by GitHub Actions) finds real-looking
keys, lets test placeholders through and never prints the key itself."""
import importlib.util
import uuid
from pathlib import Path

spec = importlib.util.spec_from_file_location("secret_scan", Path(__file__).parents[1] / "tools" / "secret_scan.py")
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)


def _kinds(line):
    out = []
    for kind, pat in scan.PATTERNS.items():
        for m in pat.finditer(line):
            value = m.group(1) if m.groups() else m.group(0)
            if not scan.PLACEHOLDER.match(value):
                out.append(kind)
    return out


def test_finds_real_looking_keys():
    fake = str(uuid.uuid4())
    assert _kinds("https://mainnet.helius-rpc.com/?" + "api-key=" + fake) == ["Helius-key"]
    assert _kinds("x = '" + "sk-" + "ant-" + "a" * 30 + "'") == ["Anthropic-key"]
    assert _kinds("[" + ",".join(["12"] * 64) + "]") == ["Solana-keypair-array"]


def test_placeholders_pass():
    assert _kinds("api-key=" + "00000000-1111-2222-3333-444444444444") == []
    assert _kinds("alchemy.com/v2/" + "SECRETKEY2" + "abcdefghijklmnop") == []


def test_repo_is_clean_and_output_has_no_key(capsys):
    assert scan.main() == 0
    assert "api-key=" not in capsys.readouterr().out
