import textwrap
from pathlib import Path

import pytest

from pmox.config import ConfigError, Settings, load_settings


@pytest.fixture
def no_config(tmp_path):
    """An explicit config_path that exists but defines nothing.

    A merely-absent sentinel path no longer works here: load_settings() now
    requires any explicitly-passed config_path to exist (see
    test_explicit_missing_config_path_errors).
    """
    path = tmp_path / "none.toml"
    path.write_text("")
    return path


def test_env_and_defaults(no_config):
    env = {"PROXMOX_HOST": "h", "PROXMOX_TOKEN_ID": "root@pam!t", "PROXMOX_TOKEN_SECRET": "s"}
    s = load_settings(env=env, config_path=no_config)
    assert s.host == "h"
    assert s.port == 8006
    assert s.verify_ssl is False
    assert s.user == "root@pam"
    assert s.token_name == "t"


def test_validate_missing(no_config):
    s = load_settings(env={}, config_path=no_config)
    with pytest.raises(ConfigError):
        s.validate()


def test_validate_bad_token_id(no_config):
    env = {"PROXMOX_HOST": "h", "PROXMOX_TOKEN_ID": "no-bang-here", "PROXMOX_TOKEN_SECRET": "s"}
    s = load_settings(env=env, config_path=no_config)
    with pytest.raises(ConfigError):
        s.validate()


def test_malformed_toml_raises_config_error(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text("this is not == toml")
    with pytest.raises(ConfigError, match="Invalid TOML"):
        load_settings(env={}, config_path=bad)


def test_file_then_env_precedence(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text(
        textwrap.dedent(
            """
            host = "filehost"
            port = 9000
            token_id = "root@pam!file"
            token_secret = "filesecret"
            verify_ssl = true
            """
        )
    )
    s = load_settings(env={"PROXMOX_HOST": "envhost"}, config_path=cfg)
    assert s.host == "envhost"  # env overrides file
    assert s.port == 9000  # from file
    assert s.verify_ssl is True  # from file
    assert s.token_secret == "filesecret"


def test_proxmox_table_in_file(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[proxmox]\nhost = "tablehost"\n')
    s = load_settings(env={}, config_path=cfg)
    assert s.host == "tablehost"


def test_verify_ssl_env_parsing(no_config):
    env = {
        "PROXMOX_HOST": "h",
        "PROXMOX_TOKEN_ID": "root@pam!t",
        "PROXMOX_TOKEN_SECRET": "s",
        "PROXMOX_VERIFY_SSL": "true",
    }
    s = load_settings(env=env, config_path=no_config)
    assert s.verify_ssl is True


def test_overrides_win_and_none_ignored(no_config):
    env = {"PROXMOX_HOST": "envhost", "PROXMOX_TOKEN_ID": "root@pam!t", "PROXMOX_TOKEN_SECRET": "s"}
    s = load_settings(
        env=env, config_path=no_config, overrides={"host": "clihost", "port": None}
    )
    assert s.host == "clihost"  # explicit override wins
    assert s.port == 8006  # None override is ignored


def test_token_properties_without_bang():
    s = Settings(token_id="root@pam")
    assert s.user == "root@pam"
    assert s.token_name is None


def test_token_properties_without_token_id():
    s = Settings()
    assert s.user is None
    assert s.token_name is None


def test_network_and_defaults_from_file(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text(textwrap.dedent(
        """
        [proxmox]
        host = "h"
        [network]
        cidr = "192.168.0.0/24"
        gateway = "192.168.0.1"
        pool = "192.168.0.200-192.168.0.250"
        nameserver = "1.1.1.1"
        [defaults]
        import_storage = "local"
        ssh_key = "~/.ssh/id_ed25519.pub"
        ciuser = "ubuntu"
        """
    ))
    s = load_settings(env={}, config_path=cfg)
    assert s.host == "h"
    assert s.net_cidr == "192.168.0.0/24"
    assert s.net_gateway == "192.168.0.1"
    assert s.net_pool == "192.168.0.200-192.168.0.250"
    assert s.net_nameserver == "1.1.1.1"
    assert s.default_import_storage == "local"
    assert s.default_ssh_key == "~/.ssh/id_ed25519.pub"
    assert s.default_ciuser == "ubuntu"


def test_network_env_overrides_file(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[network]\ncidr = "10.0.0.0/24"\n')
    s = load_settings(env={"PROXMOX_NET_CIDR": "192.168.5.0/24"}, config_path=cfg)
    assert s.net_cidr == "192.168.5.0/24"


def test_network_unset_defaults_none(no_config):
    s = load_settings(env={}, config_path=no_config)
    assert s.net_cidr is None
    assert s.default_ciuser is None


def test_non_numeric_port_raises_config_error(monkeypatch):
    monkeypatch.delenv("PMOX_CONFIG", raising=False)
    monkeypatch.setenv("PROXMOX_PORT", "abc")
    with pytest.raises(ConfigError, match="PROXMOX_PORT must be a number"):
        load_settings()


def test_non_numeric_timeout_in_toml_raises_config_error(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[proxmox]\ntimeout = "soon"\n')
    with pytest.raises(ConfigError, match="timeout must be a number"):
        load_settings(env={}, config_path=cfg)


def test_explicit_missing_config_path_errors(tmp_path):
    missing = tmp_path / "nope.toml"
    with pytest.raises(ConfigError, match="Config file not found"):
        load_settings(env={}, config_path=missing)


def test_explicit_missing_pmox_config_env_errors(monkeypatch, tmp_path):
    monkeypatch.setenv("PMOX_CONFIG", str(tmp_path / "nope.toml"))
    with pytest.raises(ConfigError, match="Config file not found"):
        load_settings()


def test_implicit_default_config_path_may_be_absent(monkeypatch, tmp_path):
    monkeypatch.delenv("PMOX_CONFIG", raising=False)
    monkeypatch.delenv("PROXMOX_HOST", raising=False)
    monkeypatch.delenv("PROXMOX_TOKEN_ID", raising=False)
    monkeypatch.delenv("PROXMOX_TOKEN_SECRET", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    # load_settings() must not raise about the missing (implicit, default-location)
    # file; only .validate() should complain, and only about the missing keys.
    settings = load_settings()
    with pytest.raises(ConfigError, match="Missing required configuration"):
        settings.validate()


def test_verify_ssl_bundle_precedence(no_config, tmp_path):
    bundle = tmp_path / "My CA.pem"
    bundle.touch()
    no_config.write_text(f'[proxmox]\nverify_ssl = "{bundle.as_posix()}"')
    assert load_settings(env={}, config_path=no_config).verify_ssl == str(bundle)

    no_config.write_text('verify_ssl = "missing.pem"')
    env = {"PROXMOX_VERIFY_SSL": str(bundle)}
    assert load_settings(env=env, config_path=no_config).verify_ssl == str(bundle)
    assert load_settings(env=env, config_path=no_config, overrides={"verify_ssl": False}).verify_ssl is False


@pytest.mark.parametrize("value", ["false", "0", "OFF", "no"])
def test_verify_ssl_disabled(no_config, value):
    assert load_settings(env={"PROXMOX_VERIFY_SSL": value}, config_path=no_config).verify_ssl is False


def test_invalid_ca_bundle(no_config, tmp_path):
    for path in (tmp_path / "missing.pem", tmp_path):
        with pytest.raises(ConfigError, match="verify_ssl CA bundle") as exc:
            load_settings(env={"PROXMOX_VERIFY_SSL": str(path)}, config_path=no_config)
        assert str(path) in str(exc.value)


def test_named_context_connection_isolation(no_config, tmp_path):
    ca = tmp_path / "node.pem"
    ca.touch()
    no_config.write_text(f"""
        [proxmox]
        host = "legacy"
        token_secret = "legacy-secret"
        [defaults]
        ciuser = "ubuntu"
        [contexts.lab-one]
        host = "one"
        token_id = "lab@pve!audit"
        port = 9000
        timeout = 8
        verify_ssl = "{ca.as_posix()}"
        [contexts.two]
        host = "two"
        token_secret = "file-secret"
        verify_ssl = true
    """)
    env = {
        "PROXMOX_HOST": "legacy-env", "PROXMOX_TOKEN_SECRET": "wrong",
        "PROXMOX_TOKEN_ID": "wrong@pve!wrong", "PROXMOX_VERIFY_SSL": "false",
        "PROXMOX_PORT": "8007", "PMOX_CONTEXT": "lab-one",
        "PROXMOX_TOKEN_SECRET_LAB_ONE": "one-secret",
        "PROXMOX_HOST_TWO": "two-env", "PROXMOX_TOKEN_SECRET_TWO": "two-secret",
    }
    one = load_settings(env=env, config_path=no_config).validate()
    assert (one.host, one.port, one.timeout) == ("one", 9000, 8)
    assert (one.token_id, one.token_secret) == ("lab@pve!audit", "one-secret")
    assert one.verify_ssl == str(ca)
    assert one.default_ciuser == "ubuntu"

    two = load_settings(env=env, config_path=no_config, context="two", overrides={"port": 9001})
    assert (two.host, two.port, two.token_secret) == ("two-env", 9001, "two-secret")
    assert two.verify_ssl is True
    assert two.token_id is None
    assert load_settings(env={}, config_path=no_config).host == "legacy"

    del env["PROXMOX_TOKEN_SECRET_LAB_ONE"]
    with pytest.raises(ConfigError, match="PROXMOX_TOKEN_SECRET_LAB_ONE"):
        load_settings(env=env, config_path=no_config).validate()


@pytest.mark.parametrize(("toml", "message"), [
    ("[contexts.other]", "Unknown context"),
    ('[contexts]\nlab = "invalid"', "context table"),
    ("[contexts.lab]\n[contexts.LAB]", "Multiple contexts"),
])
def test_invalid_context(no_config, toml, message):
    no_config.write_text(toml)
    with pytest.raises(ConfigError, match=message):
        load_settings(env={}, config_path=no_config, context="lab")
