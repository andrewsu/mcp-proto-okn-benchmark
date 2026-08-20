from pathlib import Path

import pytest

from okn_benchmark.profiles import ProfileError, load

PROFILES = Path(__file__).resolve().parents[1] / "profiles"


def test_http_profile(tmp_path):
    p = tmp_path / "remote.toml"
    p.write_text(
        'name = "svr"\n[upstream]\ntransport = "http"\nurl = "https://x/mcp"\n',
        encoding="utf-8",
    )
    prof = load(p)
    assert prof.name == "svr"
    assert prof.transport == "http"
    assert prof.url == "https://x/mcp"
    assert "https://x/mcp" in prof.describe()


def test_stdio_profile_expands_tilde(tmp_path):
    p = tmp_path / "local.toml"
    p.write_text(
        'name = "svr"\n[upstream]\ntransport = "stdio"\ncommand = "uv"\n'
        'args = ["run", "--directory", "~/somewhere", "svr"]\n',
        encoding="utf-8",
    )
    prof = load(p)
    assert prof.transport == "stdio"
    assert not any(a.startswith("~") for a in prof.args)
    assert str(Path.home()) in prof.args[2]


def test_as_dict_omits_headers(tmp_path):
    # Headers may carry credentials and conditions/<name>.json goes to disk.
    p = tmp_path / "remote.toml"
    p.write_text(
        '[upstream]\ntransport = "http"\nurl = "https://x/mcp"\n'
        '[upstream.headers]\nAuthorization = "Bearer secret"\n',
        encoding="utf-8",
    )
    d = load(p).as_dict()
    assert "secret" not in str(d)
    assert "headers" not in d


def test_missing_file():
    with pytest.raises(ProfileError, match="not found"):
        load("/nonexistent/profile.toml")


def test_missing_upstream_table(tmp_path):
    p = tmp_path / "bad.toml"
    p.write_text('name = "x"\n', encoding="utf-8")
    with pytest.raises(ProfileError, match=r"\[upstream\]"):
        load(p)


def test_bad_transport(tmp_path):
    p = tmp_path / "bad.toml"
    p.write_text('[upstream]\ntransport = "carrier-pigeon"\n', encoding="utf-8")
    with pytest.raises(ProfileError, match="stdio"):
        load(p)


def test_stdio_without_command(tmp_path):
    p = tmp_path / "bad.toml"
    p.write_text('[upstream]\ntransport = "stdio"\n', encoding="utf-8")
    with pytest.raises(ProfileError, match="needs a command"):
        load(p)


def test_http_without_url(tmp_path):
    p = tmp_path / "bad.toml"
    p.write_text('[upstream]\ntransport = "http"\n', encoding="utf-8")
    with pytest.raises(ProfileError, match="needs a url"):
        load(p)


@pytest.mark.parametrize(
    "name",
    [
        "mcp-okn.local.toml",
        "mcp-okn.remote.toml",
        "mcp-proto-okn.local.toml",
        "mcp-proto-okn.remote.toml",
    ],
)
def test_shipped_profiles_are_valid(name):
    prof = load(PROFILES / name)
    assert prof.name in {"mcp-okn", "mcp-proto-okn"}
    assert prof.transport in {"stdio", "http"}
